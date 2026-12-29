"""IT Asset Shelf Life: one page and one setting, for the Administrator and the Super Administrator (System Configuration) and
the Procurement Officer (Settings). Each of them has its own address for it (services/shared/shelf_life_settings.py)."""
from flask import flash, redirect, render_template, request
from flask_login import current_user

from services.shared import shelf_life_settings


def page(here, **layout):
    """`here`: the address of the page. `layout`: what the sidebar and the frame of the role need."""
    if request.method == "POST":
        life, remind, errors = shelf_life_settings.read_form(request.form)
        if errors:
            values = {"shelf_life_years": request.form.get("shelf_life_years", ""),
                      "shelf_life_reminder_years": request.form.get("shelf_life_reminder_years", "")}
            flash("Please correct the highlighted fields.", "error")
            return render_template("shared/shelf_life.html", save_url=here, **layout,
                                   **shelf_life_settings.page_context(values, errors)), 400
        if shelf_life_settings.save(life, remind, current_user):
            flash("Shelf life settings saved.", "success")
        else:
            flash("No changes to save.", "info")
        return redirect(here)

    return render_template("shared/shelf_life.html", save_url=here, **layout, **shelf_life_settings.page_context())
