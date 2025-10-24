# core/exceptions.py
from rest_framework.views import exception_handler as drf_handler
from rest_framework.response import Response
from rest_framework import status

def api_exception_handler(exc, context):
    resp = drf_handler(exc, context)
    if resp is not None:
        return resp
    return Response({"error": {"code": "INTERNAL_SERVER_ERROR"}}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
