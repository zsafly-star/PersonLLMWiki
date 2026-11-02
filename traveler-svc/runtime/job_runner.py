"""traveler_job 单线程消费者（v1.5.0 P3 · R3.4/D21）。

tick：due → 逐条 claim → handler → complete/fail。单线程顺序消费，
同 kind 组内按 id 升序（保序，A9）；重试节奏与终态判定在 domain/jobs。

三个 kind 的 handler：
- dispatch：mode=start/resume → 同步跑 _dispatch_loop；mode=step → 单步子会话
  （锁与 chat 已由入队方同步建好，payload 带引用）；
- deliver：人工判定结果投递回 root_chat 调度流水；成功清 delivery_failed；
  连续 3 次失败 → ticket['delivery_failed']（stage 判 person_delivery，
  stage 本身不读 job 表，保持纯函数）；
- reply：人工判定 resume 支 → resume_ticket 续跑（其内部再 enqueue dispatch）。
  DSH 不可用时抛错重试（等人启动 DSH）；其余业务拒绝视为完成。

时钟可注入（clock 返回 ISO 字符串），tick() 公开——tests/test_jobs 直接
同步驱动，不起线程。
"""
import threading
import time
from datetime import datetime

from domain import jobs, store
from runtime import dispatch, session_driver


def _message_prompt(msgs):
    """P4/R4.1：攒批消息拼一次续跑 prompt（全部未消费 user 消息，D26）。"""
    lines = ['【追加指令】用户在会话中途发来 %d 条消息：' % len(msgs)]
    for i, m in enumerate(msgs, 1):
        text = (m.get('payload') or {}).get('text') or ''
        lines.append('%d. %s' % (i, text))
    lines.append('请结合上文继续处理，并按原输出要求给出结论。')
    return '\n'.join(lines)


def _default_clock():
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


class JobRunner:
    """单线程消费者；start/stop 幂等，stop 后可重新 start。"""

    def __init__(self, app, interval=0.5, clock=None, sleeper=None):
        self.app = app
        self.interval = interval
        self._clock = clock or _default_clock
        self._sleep = sleeper or time.sleep
        self._stop_event = threading.Event()
        self._thread = None

    # ─── 生命周期 ────────────────────────────────────────

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name='traveler-jobs')
        self._thread.start()

    def stop(self, timeout=5):
        self._stop_event.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)

    def _run(self):
        while not self._stop_event.is_set():
            self._sleep(self.interval)
            if self._stop_event.is_set():
                return
            try:
                self.tick()
            except Exception:
                continue  # 单轮失败不退出消费者

    # ─── 消费 ────────────────────────────────────────────

    def tick(self):
        """消费一轮到期作业（同步执行，可单测）；返回本轮完成条数。"""
        done = 0
        with self.app.app_context():
            for job in jobs.due(now=self._clock()):
                if self._stop_event.is_set():
                    break
                claimed = jobs.claim(job['id'], now=self._clock())
                if claimed is None:
                    continue
                try:
                    self._handle(claimed)
                    jobs.complete(claimed['id'], now=self._clock())
                    done += 1
                except Exception as e:  # noqa: BLE001 —— 重试/终态统一走 fail
                    after = jobs.fail(claimed['id'], now=self._clock())
                    self._on_final_fail(claimed, after, e)
        return done

    def _handle(self, job):
        kind = job.get('kind')
        payload = job.get('payload') or {}
        ticket_id = job.get('ticket_id')
        if kind == 'dispatch':
            mode = payload.get('mode', 'start')
            if mode == 'step':
                dispatch._execute_sub_session(
                    self.app, ticket_id, job.get('step') or '',
                    payload.get('chat_id') or '', payload.get('lock_path'))
            else:  # start / resume：同步跑派发循环（resume 注入 note）
                dispatch._dispatch_loop(self.app, ticket_id, payload.get('note'))
        elif kind == 'deliver':
            self._deliver(ticket_id, payload)
        elif kind == 'reply':
            self._reply(ticket_id, payload)
        else:
            raise ValueError('未知作业类型: %s' % kind)

    def _deliver(self, ticket_id, payload):
        """投递人工判定到主对话调度流水；成功即清 delivery_failed。"""
        ticket = store.load_ticket(ticket_id)
        if ticket is None:
            return  # 工单已删：无处投递，视为完成
        dispatch._append_root_dispatch(
            ticket, payload.get('step', ''), payload.get('verdict', ''),
            payload.get('action', ''), payload.get('target', ''))
        if ticket.get('root_chat') or ticket.get('delivery_failed'):
            ticket.pop('delivery_failed', None)
            store.save_ticket(ticket)

    def _reply(self, ticket_id, payload):
        if payload.get('mode') == 'message':
            self._reply_message(ticket_id, payload)  # P4/R4.1 续话扇出
            return
        result = dispatch.resume_ticket(ticket_id, note=payload.get('note'))
        if (not result.get('ok')
                and result.get('code') == 'DSH_NOT_AVAILABLE'):
            # DSH 未启动：重试等它起来；其余业务拒绝（TICKET_BUSY 等）不重试
            raise RuntimeError(result.get('detail') or 'DSH 不可用')

    def _reply_message(self, ticket_id, payload):
        """P4 · R4.1/D25/D26：把 running chat 水位后的 user 消息一次 flush。

        drain-until-empty：一轮消费可能期间又落了新消息，循环取到没有
        新 user 消息为止（D26 攒批，一次 run_headless_json 拼全部未消费消息）。
        DSH 不可用/运行失败 → 抛错走既有重试；DSH 会话真丢（session_not_exist）
        → 标 chat lost 并视为完成（重试无意义，与 P2 会话语义一致）。
        """
        from runtime import dsh
        chat_id = payload.get('chat_id') or ''
        chat = session_driver.get_chat(chat_id) if chat_id else None
        if chat is None or chat.get('status') != 'running':
            return  # chat 已停/已删：无处续，视为完成
        dsh_sid = chat.get('dsh_session_id') or ''
        if not dsh_sid:
            return  # 无 DSH 会话 id（首跑未成即不该有此作业）：视为完成
        ticket = store.load_ticket(ticket_id)
        cwd = (ticket or {}).get('workspace') or None
        watermark = int(payload.get('flushed_seq') or 0)
        while True:
            evs = session_driver.list_events(chat_id, after_seq=watermark,
                                             limit=200)
            msgs = [e for e in evs if e.get('type') == 'text'
                    and isinstance(e.get('payload'), dict)
                    and e['payload'].get('role') == 'user']
            if not msgs:
                break
            watermark = evs[-1]['seq']
            prompt = _message_prompt(msgs)
            res = dsh.run_headless_json(prompt, session_id=dsh_sid, cwd=cwd)
            if not res.get('success'):
                if res.get('session_not_exist'):
                    session_driver.mark_chat(
                        chat_id, 'lost', code='SESSION_NOT_EXIST',
                        finished_at=self._clock())
                    return
                raise RuntimeError(res.get('error') or 'DSH 运行失败')
            session_driver.append_events(chat_id, res.get('events') or [])

    def _on_final_fail(self, job, after, exc):
        """deliver 连续 3 次失败 → delivery_failed 落工单（person_delivery）。"""
        if not after or after.get('state') != 'failed':
            return
        if job.get('kind') != 'deliver':
            return
        ticket = store.load_ticket(job.get('ticket_id'))
        if ticket is None:
            return
        ticket['delivery_failed'] = {
            'job_id': job.get('id'),
            'at': self._clock(),
            'detail': '%s: %s' % (type(exc).__name__, exc),
        }
        store.save_ticket(ticket)
