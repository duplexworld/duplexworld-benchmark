# a tiny Flask app, the fixture project of tests/test_scoring_code.py
from flask import Flask, render_template, request


def spots_left(capacity, booked):
    return max(capacity - booked, 0)


def create_app():
    app = Flask(__name__)
    sessions = [{"id": 1, "title": "Intro to Bouldering", "capacity": 8, "booked": 5},
                {"id": 2, "title": "Lead Climbing", "capacity": 6, "booked": 6}]

    @app.route("/")
    def week():
        return render_template("week.html", sessions=sessions, spots_left=spots_left)

    @app.route("/book/<int:sid>", methods=["POST"])
    def book(sid):
        s = next(x for x in sessions if x["id"] == sid)
        if spots_left(s["capacity"], s["booked"]) == 0:
            return "Sorry, this class is full.", 200
        s["booked"] += 1
        return "Booked " + s["title"] + " for " + request.form.get("name", "?")
    return app
