"""Start Job Keeper.

Run it with either:
    python app.py
    flask --app app run

The real code is in the jobkeeper/ folder. This file just builds the app.
"""
import os

from jobkeeper import create_app

app = create_app()

if __name__ == "__main__":
    # Debug mode shows detailed errors and reloads when you save a file.
    # It also lets anyone who can see an error page run Python on the
    # server, so it's only on when you ask for it:
    #     FLASK_DEBUG=1 python app.py
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
