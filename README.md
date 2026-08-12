# Practice Run — Order Fulfillment API

This mirrors what tomorrow's assessment will likely feel like: an existing
Flask app with bugs, one missing endpoint, and a test suite you need to
get passing — then deploy it.

**Goal:** do this whole cycle once tonight so the *process* (not the code)
is already familiar tomorrow: fix → test → commit → push → deploy → verify.

## 1. Local setup
```bash
python3 -m venv venv
source venv/bin/activate        # on Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## 2. Run the app
```bash
python3 app.py
# visit http://127.0.0.1:5000/orders
```

## 3. Run the tests (expect failures at first — that's the point)
```bash
python3 -m unittest test_app.py -v
# or, if you prefer pytest:
pytest test_app.py -v
```

## 4. Your task
- Fix the 3 bugs marked `# BUG` in `app.py`.
- Implement the `# TODO` endpoint (`PUT /orders/<id>/status`).
- Get all 9 tests in `test_app.py` green.
- Only peek at `SOLUTION.md` after you've genuinely tried — the value here
  is the debugging rep, not the fix itself.

## 5. Git — use the naming convention from the assessment email
```bash
git init
git add .
git commit -m "Initial commit"
# create a repo on GitHub named TC_001_<yourname>, then:
git remote add origin https://github.com/<your-username>/TC_001_<yourname>.git
git branch -M main
git push -u origin main
```

## 6. Deploy to Render (free tier)
1. Go to https://render.com and sign in with GitHub.
2. **New +** → **Web Service** → pick your `TC_001_<yourname>` repo.
3. Name the service `TC_001_<yourname>` too (matches the required prefix).
4. Environment: **Python 3**.
5. Build command: `pip install -r requirements.txt`
6. Start command: `gunicorn app:app` (already in the `Procfile`, Render
   usually auto-detects it, but set it explicitly if asked).
7. Click **Create Web Service** and wait for the build to go live.
8. Hit `https://<your-service>.onrender.com/orders` to confirm it's serving.

Do this dry run once tonight and the real deploy tomorrow will just be
"same steps, different repo" — one less thing to figure out under time
pressure.

## 7. Be ready to explain your reasoning
The email specifically says they'll check whether you understand your own
code, not just whether it works. As you fix each bug, jot one line for
yourself: *what was broken, why, and how you found it.* That's usually
exactly what the follow-up discussion asks about.