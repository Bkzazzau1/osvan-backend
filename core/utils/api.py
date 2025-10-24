from rest_framework.response import Response

def ok(data=None, status=200, message=None):
    payload = {"status": "ok"}
    if message is not None:
        payload["message"] = message
    payload["data"] = {} if data is None else data
    return Response(payload, status=status)

def err(message, code=None, status=400, data=None):
    payload = {
        "status": "error",
        "error": {"message": message}
    }
    if code:
        payload["error"]["code"] = code
    if data is not None:
        payload["data"] = data
    return Response(payload, status=status)
