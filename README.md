# Job Keeper

A job application tracker with a built-in job search and resume builder.
Built with Python and Flask, a SQLite database, and plain HTML, CSS and JavaScript.

## Features

- **Track applications.** Add, edit and delete applications, each with a status (Saved → Applied → Interview → Offer / Rejected), notes, an interview date and a link to the job posting.
- **Table or board view.** Sort and search the table, or drag cards between status columns on the board.
- **Wishlist, Active and Closed tabs** separate jobs you haven't applied to yet, ones in progress, and ones that ended.
- **History.** Each application shows when it moved through each status.
- **Interviews page.** Upcoming interviews in date order, plus any that still need a date.
- **Reminders.** The bell counts interviews in the next 2 days and applications with no update after 14 days, so you know when to follow up.
- **Undo delete.** Deleting shows an Undo button. Deleted applications are kept for a day, then removed for good.
- **Export to CSV.** Download everything as a spreadsheet.
- **Find jobs.** Search remote jobs from [Jobicy](https://jobicy.com/) and federal jobs from [USAJOBS](https://www.usajobs.gov/). It suggests spelling fixes, and one click adds a job to your tracker.
- **Resume builder.** Edit with a live preview, save it to your account, and print or save it as a PDF.
- **Accounts.** Sign up and log in with hashed passwords, a profile picture, and light and dark modes.

## Run it locally

```bash
git clone https://github.com/Karahnpennick/JobKeeper.git
cd JobKeeper
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                    # then open http://127.0.0.1:5000
```

For debug mode (auto-reload and detailed errors), use `FLASK_DEBUG=1 python app.py`.
Keep it off anywhere other than your own computer.

### Optional settings (environment variables)

| Variable | What it does |
| --- | --- |
| `SECRET_KEY` | Signs login cookies. If it isn't set, a random one is saved in `instance/secret_key`. Set it when you deploy. |
| `USAJOBS_API_KEY`, `USAJOBS_USER_AGENT` | Turn on federal job listings. Get a free key at [developer.usajobs.gov](https://developer.usajobs.gov/apirequest/). The user agent is the email you registered with. |

## Run the tests

```bash
pip install -r requirements-dev.txt
pytest
```

Each test gets its own temporary database, and the job feeds are faked,
so the tests never touch your real data or the internet.

## Project layout

```
app.py                 starts the app
jobkeeper/
  __init__.py          create_app(): settings, blueprints, CSRF check
  db.py                database connection and table setup
  security.py          password hashing, @login_required, CSRF tokens
  auth.py              sign up, log in, log out, account page
  applications.py      Tracker + Interviews pages, applications API, history, undo, CSV export
  job_search.py        Find Jobs page + search API
  feeds.py             fetching and cleaning Jobicy / USAJOBS listings
  resume.py            resume builder page + API
templates/
  base.html            shared layout: sidebar, theme, scripts
  index.html (Tracker), interviews.html, jobs.html, resume.html, account.html, auth.html
static/
  app.css              shared layout styles
  robot.css            the robotic theme
  app.js               shared JS: theme toggle, api() helper, toasts
tests/                 pytest tests
```

## Security notes

- Passwords are stored as salted PBKDF2 hashes, never as plain text.
- Every form and API call that changes data needs a CSRF token.
- Each database query is limited to the logged-in user's own rows.
- Text typed by users is escaped before it's shown, and job links must be `http(s)://`.
- In CSV exports, cells that start with `=`, `+`, `-` or `@` get a leading `'` so spreadsheet apps don't run them as formulas.
