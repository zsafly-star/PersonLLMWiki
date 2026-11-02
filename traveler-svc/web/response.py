from flask import jsonify

def success_response(data=None, message='操作成功'):
    return jsonify({
        'code': 200,
        'message': message,
        'data': data
    })

def error_response(message='操作失败', code=400, data=None):
    # v1.5.1 P1 复核观察项①：data 可选——propose 的 HTTP 镜像用它带机器可读的
    # 领域码（data.code），其余调用方不传，响应与 v1.5.0 完全一致
    return jsonify({
        'code': code,
        'message': message,
        'data': data
    })
