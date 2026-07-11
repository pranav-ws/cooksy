import os
import sqlite3
import requests
from cs50 import SQL
from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, session
from flask_session import Session
from werkzeug.security import check_password_hash, generate_password_hash
from helpers import login_required, apology, strip_html

app = Flask(__name__)

# Flask needs a secret key to sign the session cookie (even with server-side
# sessions). In production, set SECRET_KEY as an environment variable.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-insecure-key-change-me")

# Configure session to use filesystem
app.config["SESSION_PERMANENT"] = False
app.config["SESSION_TYPE"] = "filesystem"
Session(app)

# CS50's SQL wrapper (unlike raw sqlite3) requires the database file to
# already exist on disk before it will connect — it won't create one for
# you. Touch the file first so a fresh clone/deploy doesn't crash here.
DB_PATH = "pantry.db"
if not os.path.exists(DB_PATH):
    sqlite3.connect(DB_PATH).close()

# Configure CS50 Library to use SQLite database
db = SQL(f"sqlite:///{DB_PATH}")

# Create tables on startup if they don't exist yet, so the repo doesn't need
# to ship a pantry.db with anyone's data in it — a fresh deploy just works.
db.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        hash TEXT NOT NULL
    )
""")
db.execute("""
    CREATE TABLE IF NOT EXISTS favorites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        recipe_id INTEGER NOT NULL,
        recipe_title TEXT NOT NULL,
        image_url TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )
""")

# Load the .env file first!
load_dotenv()

# Now safely get the key
API_KEY = os.environ.get("SPOONACULAR_API_KEY")

@app.after_request
def after_request(response):
    """Ensure responses aren't cached"""
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Expires"] = 0
    response.headers["Pragma"] = "no-cache"
    return response

@app.route("/", methods=["GET"])
@login_required
def index():
    """Main Search Page / Dashboard"""
    # Search is a GET (with ?ingredients=...) rather than a POST, since it
    # doesn't change any state on the server. This also means the browser
    # can safely cache/revisit results pages with its normal back button,
    # instead of throwing ERR_CACHE_MISS on a stale POST response.
    ingredients = request.args.get("ingredients")

    if ingredients:
        # 1. Make the API request to Spoonacular
        url = "https://api.spoonacular.com/recipes/findByIngredients"
        params = {
            "ingredients": ingredients,
            "number": 9,
            "ranking": 2,          # Maximize used ingredients over minimizing missing ones
            "ignorePantry": True,  # Don't count salt/oil/water etc. against the match
            "apiKey": API_KEY
        }

        response = requests.get(url, params=params)

        # 2. Parse the JSON response
        if response.status_code == 200:
            recipes = response.json()
            # 3. Pass the data to your results page
            return render_template("results.html", recipes=recipes, searched_ingredients=ingredients)
        else:
            return apology("Could not fetch recipes", 500)

    else:
        # Dashboard: greet the user and show a quick snapshot of their activity
        favorites_count = db.execute(
            "SELECT COUNT(*) AS count FROM favorites WHERE user_id = ?", session["user_id"]
        )[0]["count"]

        return render_template(
            "index.html",
            username=session.get("username"),
            favorites_count=favorites_count,
        )

@app.route("/save", methods=["POST"])
@login_required
def save_recipe():
    """Save a recipe to user's favorites"""
    if not session.get("user_id"):
        return redirect("/login")
    # 1. Get recipe ID, title, and image URL from the form submission
    recipe_id = request.form.get("recipe_id")
    title = request.form.get("title")
    image_url = request.form.get("image_url")

    if not recipe_id or not title:
        return apology("Missing recipe data", 400)

    # 2. Avoid saving the same recipe twice for the same user
    existing = db.execute(
        "SELECT id FROM favorites WHERE user_id = ? AND recipe_id = ?",
        session["user_id"], recipe_id
    )
    if existing:
        flash("Already in your favorites!")
        return redirect("/favorites")

    # 3. INSERT into your favorites table linking it to session["user_id"]
    db.execute("INSERT INTO favorites (user_id, recipe_id, recipe_title, image_url) VALUES (?, ?, ?, ?)", session["user_id"], recipe_id, title, image_url)
    flash("Recipe Saved!")
    return redirect("/favorites")

@app.route("/unsave/<int:favorite_id>", methods=["POST"])
@login_required
def unsave_recipe(favorite_id):
    """Remove a recipe from user's favorites"""
    # Only allow deleting a favorite that belongs to the logged-in user
    db.execute(
        "DELETE FROM favorites WHERE id = ? AND user_id = ?",
        favorite_id, session["user_id"]
    )
    flash("Recipe removed from favorites.")
    return redirect("/favorites")

@app.route("/settings")
@login_required
def settings():
    """Settings & accessibility panel"""
    return render_template("settings.html", username=session.get("username"))

@app.route("/favorites")
@login_required
def favorites():
    """Show saved recipes"""
    if not session.get("user_id"):
        return redirect("/login")
    # 1. Query the database for all recipes saved by session["user_id"]
    query = db.execute("SELECT * FROM favorites WHERE user_id = ?", session["user_id"])
    # 2. Pass that data to the template
    return render_template("favorites.html", recipes=query)

@app.route("/recipe/<int:recipe_id>")
@login_required
def recipe_detail(recipe_id):
    """Show full recipe details (ingredients + instructions) on our own site."""
    url = f"https://api.spoonacular.com/recipes/{recipe_id}/information"
    params = {"apiKey": API_KEY, "includeNutrition": "false"}

    response = requests.get(url, params=params)

    if response.status_code != 200:
        return apology("Could not fetch recipe details", 500)

    data = response.json()

    # Flatten the ingredient list into simple display strings
    ingredients = [
        ing.get("original") for ing in data.get("extendedIngredients", [])
    ]

    # Pull step-by-step instructions if Spoonacular provides structured steps
    steps = []
    analyzed = data.get("analyzedInstructions", [])
    if analyzed and analyzed[0].get("steps"):
        steps = [s.get("step") for s in analyzed[0]["steps"]]

    # Check whether this recipe is already saved by the current user
    already_saved = db.execute(
        "SELECT id FROM favorites WHERE user_id = ? AND recipe_id = ?",
        session["user_id"], recipe_id
    )

    # Spoonacular's "summary" field is HTML with outbound links baked in.
    # Strip all tags so we can show the description text without ever
    # sending someone off Cooksy.
    summary = strip_html(data.get("summary", ""))

    # Build a friendly list of diet/quality badges from the boolean flags
    # Spoonacular returns, plus its own "diets" list.
    badges = list(dict.fromkeys(data.get("diets", [])))  # de-duplicated, order preserved
    flag_labels = {
        "vegetarian": "Vegetarian",
        "vegan": "Vegan",
        "glutenFree": "Gluten-Free",
        "dairyFree": "Dairy-Free",
        "veryHealthy": "Very Healthy",
        "cheap": "Budget-Friendly",
        "veryPopular": "Popular",
        "sustainable": "Sustainable",
    }
    for flag, label in flag_labels.items():
        if data.get(flag) and label.lower() not in [b.lower() for b in badges]:
            badges.append(label)

    price_per_serving = data.get("pricePerServing")

    recipe = {
        "id": data.get("id"),
        "title": data.get("title"),
        "image": data.get("image"),
        "ready_in_minutes": data.get("readyInMinutes"),
        "servings": data.get("servings"),
        "ingredients": ingredients,
        "steps": steps,
        "summary": summary,
        "badges": badges,
        "cuisines": data.get("cuisines", []),
        "dish_types": [d.title() for d in data.get("dishTypes", [])],
        "health_score": data.get("healthScore"),
        "price_per_serving": round(price_per_serving / 100, 2) if price_per_serving else None,
    }

    return render_template("recipe.html", recipe=recipe, already_saved=bool(already_saved))

@app.route("/login", methods=["GET", "POST"])
def login():
    """Log user in"""
    if request.method == "POST":
        # 1. Forget any user_id
        session.clear()

        # 2. Ensure username was submitted
        if not request.form.get("username"):
            return apology("must provide username", 400)

        # 3. Ensure password was submitted
        elif not request.form.get("password"):
            return apology("must provide password", 400)

        # 4. Query database for username
        rows = db.execute("SELECT * FROM users WHERE username = ?", request.form.get("username"))

        # 5. Ensure username exists and password is correct
        if len(rows) != 1 or not check_password_hash(rows[0]["hash"], request.form.get("password")):
            return apology("invalid username and/or password", 400)

        # 6. Remember which user has logged in
        session["user_id"] = rows[0]["id"]
        session["username"] = rows[0]["username"]

        # 7. Redirect user to home page
        return redirect("/")
    return render_template("login.html")

@app.route("/logout")
def logout():
    """Log user out"""
    session.clear()
    return redirect("/")

@app.route("/register", methods=["GET", "POST"])
def register():
    """Register user"""
    if request.method == "POST":
        # 1. Ensure username was submitted
        if not request.form.get("username"):
            return apology("must provide username", 400)

        # 2. Ensure password was submitted
        elif not request.form.get("password"):
            return apology("must provide password", 400)

        # 3. Ensure password confirmation was submitted
        elif not request.form.get("confirmation"):
            return apology("must confirm password", 400)

        # 4. Ensure password and confirmation match
        elif request.form.get("password") != request.form.get("confirmation"):
            return apology("passwords do not match", 400)

        # 5. Hash the password
        hash = generate_password_hash(request.form.get("password"))

        # 6. Attempt to insert the new user into the database
        try:
            new_user_id = db.execute("INSERT INTO users (username, hash) VALUES (?, ?)", request.form.get("username"), hash)
        except:
            return apology("username already taken", 400)

        # 7. Remember which user has logged in
        session["user_id"] = new_user_id
        session["username"] = request.form.get("username")

        # 8. Redirect user to home page
        return redirect("/")
    return render_template("register.html")

if __name__ == "__main__":
    app.run(debug=True)
