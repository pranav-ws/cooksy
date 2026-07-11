import os
import re
import requests
import urllib.parse

from flask import redirect, render_template, request, session
from functools import wraps

def apology(message, code=400):
    """Render message as an apology to user."""
    return render_template("apology.html", top=code, bottom=message), code

def strip_html(raw_html):
    """
    Strip HTML tags from a string (Spoonacular's recipe "summary" field
    comes back as HTML, including outbound links). We only want the
    plain text so nothing on the page ever points off Cooksy.
    """
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", "", raw_html)
    # Collapse the double spaces left behind by removed tags
    return re.sub(r"\s{2,}", " ", text).strip()

def login_required(f):
    """
    Decorate routes to require login.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get("user_id") is None:
            return redirect("/login")
        return f(*args, **kwargs)
    return decorated_function