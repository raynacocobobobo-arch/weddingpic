"""Example adapter for the existing workbench. Call ONLY after company auth.
Never use client-supplied ID, name, roles or active status. Do not log token headers.
"""
import base64
import hashlib
import hmac
import json
import time

def signed_headers(employee_id, name, app_roles, active, gateway_key):
    if not active: raise PermissionError("inactive employee")
    data={"sub":str(employee_id),"name":name,
          "roles":sorted({"manager" if r=="finance" else r for r in app_roles}&{"chef","manager"}),
          "aud":"enwan-meal","active":True,"exp":int(time.time())+45}
    raw=base64.urlsafe_b64encode(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode()).decode().rstrip("=")
    return {"X-Meal-Identity":raw,
            "X-Meal-Signature":hmac.new(gateway_key.encode(),raw.encode(),hashlib.sha256).hexdigest()}
