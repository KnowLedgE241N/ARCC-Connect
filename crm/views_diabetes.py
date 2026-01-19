from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404

from forms_builder.models import FormDefinition, FormField
from .forms import DiabetesRiskForm
from .models import DiabetesRiskAssessment

from .utils_diabetes import calculate_bmi, bmi_score, waist_score, age_score, age_from_dob


@login_required
def diabetes_risk_form(request, pk: int):
    form_def = get_object_or_404(FormDefinition, pk=pk)

    form = DiabetesRiskForm(request.POST or None)

    # Apply drag & drop ordering
    ordered_keys = list(
        FormField.objects.filter(form=form_def)
        .order_by("order", "id")
        .values_list("key", flat=True)
    )
    form.order_fields([k for k in ordered_keys if k in form.fields])

    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data

        # --- Calculations ---
        bmi = calculate_bmi(cd["height_cm"], cd["weight_kg"])
        age_pts = age_score(age_from_dob(cd["date_of_birth"]))
        gender_pts = {"F": 0, "M": 1}[cd["gender"]]
        eth_pts = {"WHITE": 0, "OTHER": 6}[cd["ethnicity"]]
        fam_pts = {"YES": 5, "NO": 0}[cd["family_history"]]
        bp_pts = {"YES": 5, "NO": 0}[cd["high_bp"]]

        waist_pts = waist_score(cd["waist_cm"])
        bmi_pts = bmi_score(bmi)

        total = age_pts + gender_pts + eth_pts + fam_pts + waist_pts + bmi_pts + bp_pts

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

    return render(request, "crm/diabetes_form.html", {
        "form": form,
        "form_def": form_def,
    })
