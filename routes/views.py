import re

from rest_framework.decorators import api_view
from rest_framework.response import Response
from .services import plan_route

@api_view(["GET"])
def health(request):
    return Response({"status": "ok"})

@api_view(["GET", "POST"])
def fuel_route(request):
    data = request.data if request.method == "POST" else request.query_params
    start = (data.get("start") or "").strip()
    finish = (data.get("finish") or "").strip()
    if not start or not finish:
        return Response({"error": "Provide both 'start' and 'finish' locations within the USA, e.g. 'Chicago, IL'."}, status=400)
    if re.sub(r"[^a-z0-9]", "", start.lower()) == re.sub(r"[^a-z0-9]", "", finish.lower()):
        return Response({"error": "Start and finish must be different locations."}, status=400)
    try:
        return Response(plan_route(start, finish))
    except ValueError as exc:
        return Response({"error": str(exc)}, status=422)
    except Exception:
        return Response({"error": "Routing service unavailable, please retry."}, status=502)
