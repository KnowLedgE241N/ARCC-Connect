from datetime import date, timedelta
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse, HttpResponseBadRequest
from django.shortcuts import render, redirect
from django.utils import timezone
from django.conf import settings
from django.urls import reverse
from django.core.files.storage import default_storage
from django.utils.text import get_valid_filename
from uuid import uuid4
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import json
from accounts.utils import can_fill_forms, can_access_tables
from forms_builder.models import FormDefinition, FormSubmission, FormField
from .models import DiabetesRiskAssessment, AutomationWorkflow
from .automation_runner import send_email_blocks
from .forms import DiabetesRiskForm
from .utils_diabetes import (
    calculate_bmi,
    bmi_score,
    waist_score,
    age_score,
    age_from_dob,
)
from collections import Counter

# -----------------------------
# Diabetes Risk (combined form)
# -----------------------------
@login_required
def diabetes_risk_create(request):
    if not can_fill_forms(request.user):
        raise Http404()

    if request.method == "POST":
        form = DiabetesRiskForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data

            bmi = calculate_bmi(cd["height_cm"], cd["weight_kg"])

            # points
            age = age_from_dob(cd["date_of_birth"])
            age_pts = age_score(age)

            gender_pts = {"F": 0, "M": 1}[cd["gender"]]
            eth_pts = {"WHITE": 0, "OTHER": 6}[cd["ethnicity"]]
            fam_pts = {"YES": 5, "NO": 0}[cd["family_history"]]
            bp_pts = {"YES": 5, "NO": 0}[cd["high_bp"]]
            bmi_pts = bmi_score(bmi)
            waist_pts = waist_score(cd["waist_cm"])

            total = age_pts + gender_pts + eth_pts + fam_pts + bmi_pts + waist_pts + bp_pts

            DiabetesRiskAssessment.objects.create(
                submitted_by=request.user,

                forename=cd["forename"],
                surname=cd["surname"],
                gender=cd["gender"],
                ethnicity=cd["ethnicity"],
                postcode=cd.get("postcode", "") or "",
                gp=cd.get("gp", "") or "",
                date_of_birth=cd["date_of_birth"],

                systolic=cd.get("systolic"),
                diastolic=cd.get("diastolic"),
                pulse=cd.get("pulse"),

                waist_cm=cd["waist_cm"],
                height_cm=cd["height_cm"],
                weight_kg=cd["weight_kg"],
                bmi=bmi,
                total_score=total,
            )

            return render(request, "crm/diabetes_result.html", {
                "total": total,
                "bmi": bmi,
                "waist_score": waist_pts,
            })
    else:
        form = DiabetesRiskForm()

    return render(request, "crm/diabetes_form.html", {"form": form})

def _person_key(record) -> str:
    # Prefer DOB + postcode (best)
    if isinstance(record, dict):
        dob = (record or {}).get("date_of_birth", "") or ""
        pc = (record or {}).get("postcode", "") or ""
        fn = (record or {}).get("forename", "") or ""
        sn = (record or {}).get("surname", "") or ""
    else:
        dob = getattr(record, "date_of_birth", "") or ""
        pc = getattr(record, "postcode", "") or ""
        fn = getattr(record, "forename", "") or ""
        sn = getattr(record, "surname", "") or ""
    return f"{dob}|{pc}|{str(fn).lower()}|{str(sn).lower()}"


def _to_float(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None

def _age_band(age: int) -> str:
    if age < 30:
        return "18-29"
    if age < 45:
        return "30-44"
    if age < 60:
        return "45-59"
    if age < 75:
        return "60-74"
    return "75+"

@login_required
def dashboard(request):
    qs = FormSubmission.objects.all()

    today = timezone.localdate()
    range_days = (request.GET.get("range") or "30d").lower()
    range_map = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}
    days = range_map.get(range_days, 30)
    start_day = today - timedelta(days=days)

    total = qs.count()
    this_month = qs.filter(submitted_at__date__gte=date(today.year, today.month, 1)).count()

    # Unique people (DOB + postcode + name)
    people = set()
    person_counts = Counter()
    for s in qs.only("forename", "surname", "postcode", "date_of_birth"):
        key = _person_key(s)
        people.add(key)
        person_counts[key] += 1
    unique_people = len(people)

    # Daily submissions over selected range
    day_counts = Counter()
    for s in qs.filter(submitted_at__date__gte=start_day).only("submitted_at"):
        day_counts[s.submitted_at.date()] += 1
    series_counts = [
        {"date": (start_day + timedelta(days=i)).isoformat(),
         "count": day_counts.get(start_day + timedelta(days=i), 0)}
        for i in range(days + 1)
    ]

    top_people = []
    if person_counts:
        # Map key back to a representative record
        people_map = {}
        for s in qs.only("forename", "surname", "postcode", "date_of_birth"):
            key = _person_key(s)
            if key not in people_map:
                people_map[key] = {
                    "name": f"{(s.forename or '').strip().title()} {(s.surname or '').strip().title()}".strip(),
                    "postcode": (s.postcode or "").strip().upper(),
                    "count": person_counts[key],
                }
        top_people = sorted(people_map.values(), key=lambda x: x["count"], reverse=True)[:5]

    forms_count = qs.values("form_id").distinct().count()

    return render(request, "crm/dashboard.html", {
        "kpis": {
            "total": total,
            "this_month": this_month,
            "unique_people": unique_people,
        },
        "forms_count": forms_count,
        "series_counts": series_counts,
        "range_days": range_days,
        "top_people": top_people,
    })


@login_required
def dashboard_data(request):
    qs = FormSubmission.objects.all()

    today = timezone.localdate()
    range_days = (request.GET.get("range") or "30d").lower()
    range_map = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}
    days = range_map.get(range_days, 30)
    start_day = today - timedelta(days=days)

    day_counts = Counter()
    for s in qs.filter(submitted_at__date__gte=start_day).only("submitted_at"):
        day_counts[s.submitted_at.date()] += 1
    series_counts = [
        {"date": (start_day + timedelta(days=i)).isoformat(),
         "count": day_counts.get(start_day + timedelta(days=i), 0)}
        for i in range(days + 1)
    ]

    return JsonResponse({"ok": True, "series_counts": series_counts})


@login_required
def analytics_page(request):
    if not can_access_tables(request.user):
        raise Http404()

    forms = FormDefinition.objects.order_by("-created_at")
    form_id = request.GET.get("form_id")
    if form_id and form_id != "all":
        form_def = FormDefinition.objects.filter(pk=form_id).first()
    else:
        form_def = None

    if form_def:
        qs = FormSubmission.objects.filter(form=form_def)
    else:
        qs = FormSubmission.objects.all()

    today = timezone.localdate()
    last_7 = today - timedelta(days=7)
    start_week = today - timedelta(weeks=11)
    start_week = start_week - timedelta(days=start_week.weekday())

    total = qs.count()
    last_7_count = qs.filter(submitted_at__date__gte=last_7).count()

    # Weekly submissions (last 12 weeks)
    week_counts = Counter()
    for s in qs.filter(submitted_at__date__gte=start_week).only("submitted_at"):
        wk = s.submitted_at.date() - timedelta(days=s.submitted_at.date().weekday())
        week_counts[wk] += 1

    weekly_series = []
    for i in range(12):
        wk = start_week + timedelta(days=i * 7)
        weekly_series.append({
            "week": wk.isoformat(),
            "count": week_counts.get(wk, 0),
        })

    # Unique people (DOB + postcode + name)
    people = set()
    for s in qs.only("forename", "surname", "postcode", "date_of_birth"):
        people.add(_person_key(s))
    unique_people = len(people)

    # Gender mix (from answers)
    gender_counts = Counter()
    gender_with_value = 0
    for s in qs.only("answers"):
        ans = s.answers or {}
        raw = ans.get("gender") or ans.get("sex") or ""
        gender = str(raw).strip().upper()
        if not gender:
            continue
        gender_with_value += 1
        if gender in ("M", "MALE"):
            gender_counts["Male"] += 1
        elif gender in ("F", "FEMALE"):
            gender_counts["Female"] += 1
        else:
            gender_counts["Other"] += 1
    gender_dist = [{"label": k, "count": v} for k, v in gender_counts.items()]

    # Age bands
    age_counts = Counter()
    for s in qs.only("date_of_birth"):
        if not s.date_of_birth:
            continue
        age = age_from_dob(s.date_of_birth)
        age_counts[_age_band(age)] += 1
    age_bands = [{"label": k, "count": v} for k, v in age_counts.items()]

    # Top postcodes
    postcode_counts = Counter()
    postcode_with_value = 0
    for s in qs.only("postcode"):
        pc = (s.postcode or "").strip().upper()
        if pc:
            postcode_with_value += 1
            postcode_counts[pc] += 1
    top_postcodes = [
        {"postcode": k, "count": v}
        for k, v in postcode_counts.most_common(5)
    ]

    return render(request, "crm/analytics.html", {
        "forms": forms,
        "form_def": form_def,
        "form_id": form_id,
        "kpis": {
            "total": total,
            "last_7": last_7_count,
            "unique_people": unique_people,
            "dob_coverage": round((sum(age_counts.values()) / total) * 100, 1) if total else None,
        },
        "weekly_series": weekly_series,
        "gender_dist": gender_dist,
        "age_bands": age_bands,
        "top_postcodes": top_postcodes,
        "data_coverage": {
            "dob": round((sum(age_counts.values()) / total) * 100, 1) if total else None,
            "postcode": round((postcode_with_value / total) * 100, 1) if total else None,
            "gender": round((gender_with_value / total) * 100, 1) if total else None,
        },
    })


@login_required
def automation_page(request):
    if not can_access_tables(request.user):
        raise Http404()

    forms = list(FormDefinition.objects.order_by("name"))
    fields_by_form = {
        f.id: list(FormField.objects.filter(form=f).order_by("order", "id").values("key", "label"))
        for f in forms
    }

    workflows = list(
        AutomationWorkflow.objects.filter(created_by=request.user).values(
            "id",
            "name",
            "flow",
            "updated_at",
        )
    )

    return render(request, "crm/automation.html", {
        "forms": forms,
        "forms_data": [{"id": f.id, "name": f.name} for f in forms],
        "fields_by_form": fields_by_form,
        "outlook_connected": bool(request.session.get("outlook_connected")),
        "outlook_email": request.session.get("outlook_email", ""),
        "workflows": workflows,
    })


@login_required
def outlook_connect(request):
    if not can_access_tables(request.user):
        raise Http404()

    client_id = settings.OUTLOOK_OAUTH_CLIENT_ID
    if not client_id:
        return HttpResponseBadRequest("Outlook OAuth not configured.")

    tenant = settings.OUTLOOK_OAUTH_TENANT_ID or "common"
    redirect_uri = settings.OUTLOOK_OAUTH_REDIRECT_URI or request.build_absolute_uri(
        reverse("outlook_callback")
    )
    scope = settings.OUTLOOK_OAUTH_SCOPES
    next_url = request.GET.get("next", "/automation/")
    request.session["outlook_oauth_next"] = next_url

    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "response_mode": "query",
        "scope": scope,
        "state": "automation",
        "prompt": "consent",
    }
    auth_url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?{urlencode(params)}"
    return redirect(auth_url)


@login_required
def outlook_callback(request):
    if not can_access_tables(request.user):
        raise Http404()

    if request.GET.get("error"):
        return HttpResponseBadRequest("Outlook OAuth failed.")
    if not request.GET.get("code"):
        return HttpResponseBadRequest("Missing OAuth code.")

    client_id = settings.OUTLOOK_OAUTH_CLIENT_ID
    client_secret = settings.OUTLOOK_OAUTH_CLIENT_SECRET
    tenant = settings.OUTLOOK_OAUTH_TENANT_ID or "common"
    redirect_uri = settings.OUTLOOK_OAUTH_REDIRECT_URI or request.build_absolute_uri(
        reverse("outlook_callback")
    )
    scope = settings.OUTLOOK_OAUTH_SCOPES
    code = request.GET.get("code")

    if not (client_id and client_secret):
        return HttpResponseBadRequest("Outlook OAuth not configured.")

    token_url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
    data = urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "scope": scope,
    }).encode("utf-8")

    try:
        req = Request(token_url, data=data, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return HttpResponseBadRequest(f"Token exchange failed: {exc.reason}")
    except URLError:
        return HttpResponseBadRequest("Token exchange failed: network error.")

    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    if not access_token:
        return HttpResponseBadRequest("Token exchange failed: no access token.")

    outlook_email = ""
    try:
        profile_req = Request("https://graph.microsoft.com/v1.0/me", method="GET")
        profile_req.add_header("Authorization", f"Bearer {access_token}")
        with urlopen(profile_req, timeout=10) as profile_resp:
            profile = json.loads(profile_resp.read().decode("utf-8"))
            outlook_email = profile.get("mail") or profile.get("userPrincipalName") or ""
    except (HTTPError, URLError, ValueError):
        outlook_email = ""

    request.session["outlook_connected"] = True
    request.session["outlook_access_token"] = access_token
    if refresh_token:
        request.session["outlook_refresh_token"] = refresh_token
    if outlook_email:
        request.session["outlook_email"] = outlook_email
    next_url = request.session.pop("outlook_oauth_next", "/automation/")
    return redirect(next_url)


@login_required
def outlook_disconnect(request):
    if not can_access_tables(request.user):
        raise Http404()
    keys = [
        "outlook_connected",
        "outlook_access_token",
        "outlook_refresh_token",
        "outlook_email",
    ]
    for key in keys:
        request.session.pop(key, None)
    next_url = request.GET.get("next", "/automation/")
    return redirect(next_url)


@login_required
def automation_run_once(request):
    if not can_access_tables(request.user):
        raise Http404()
    if request.method != "POST":
        return JsonResponse({"error": "Invalid method."}, status=400)

    if not request.session.get("outlook_connected"):
        return JsonResponse({"error": "Outlook not connected."}, status=400)

    access_token = request.session.get("outlook_access_token")
    if not access_token:
        return JsonResponse({"error": "Missing Outlook access token."}, status=400)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except ValueError:
        return JsonResponse({"error": "Invalid payload."}, status=400)

    flow = payload.get("flow") or []
    email_blocks = [b for b in flow if b.get("type") == "email"]
    if not email_blocks:
        return JsonResponse({"error": "No email steps to send."}, status=400)

    sent, errors = send_email_blocks(access_token, email_blocks)

    if sent == 0:
        return JsonResponse({"error": "No email sent.", "errors": errors}, status=400)

    return JsonResponse({"sent": sent, "errors": errors})


@login_required
def automation_upload_lookup(request):
    if not can_access_tables(request.user):
        raise Http404()
    if request.method != "POST":
        return JsonResponse({"error": "Invalid method."}, status=400)

    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"error": "Missing file."}, status=400)

    name = get_valid_filename(upload.name or "lookup.csv")
    if not name.lower().endswith(".csv"):
        return JsonResponse({"error": "Only CSV files are supported."}, status=400)

    path = f"automation/lookups/user_{request.user.id}/{uuid4().hex}_{name}"
    saved_path = default_storage.save(path, upload)

    return JsonResponse({
        "ok": True,
        "file_path": saved_path,
        "file_name": name,
    })


@login_required
def automation_save(request):
    if not can_access_tables(request.user):
        raise Http404()
    if request.method != "POST":
        return JsonResponse({"error": "Invalid method."}, status=400)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except ValueError:
        return JsonResponse({"error": "Invalid payload."}, status=400)

    name = (payload.get("name") or "").strip()
    flow = payload.get("flow") or []
    if not name:
        return JsonResponse({"error": "Missing workflow name."}, status=400)
    if not isinstance(flow, list) or not flow:
        return JsonResponse({"error": "Flow is empty."}, status=400)

    workflow_id = payload.get("id")
    if workflow_id:
        obj = AutomationWorkflow.objects.filter(
            id=workflow_id,
            created_by=request.user,
        ).first()
        if not obj:
            return JsonResponse({"error": "Workflow not found."}, status=404)
        obj.name = name
        obj.flow = flow
        obj.save(update_fields=["name", "flow", "updated_at"])
    else:
        obj = AutomationWorkflow.objects.create(
            created_by=request.user,
            name=name,
            flow=flow,
        )

    return JsonResponse({
        "ok": True,
        "workflow": {
            "id": obj.id,
            "name": obj.name,
            "flow": obj.flow,
        },
    })


@login_required
def automation_delete(request, workflow_id: int):
    if not can_access_tables(request.user):
        raise Http404()
    if request.method != "POST":
        return JsonResponse({"error": "Invalid method."}, status=400)

    obj = AutomationWorkflow.objects.filter(
        id=workflow_id,
        created_by=request.user,
    ).first()
    if not obj:
        return JsonResponse({"error": "Workflow not found."}, status=404)
    obj.delete()
    return JsonResponse({"ok": True})
