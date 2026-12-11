# JEE Student App

## Features
- Student registration and OTP verification
- Topic-wise JEE MCQ and numerical mock tests
- Countdown test session, scoring, answer key and solutions
- Admin uploads for PDF/TXT notes and formula sheets
- Ask Om AI tutor
- Performance charts and weak-topic tracking
- SQLite storage

## Run locally
1. Install Python 3.10 or newer.
2. Open a terminal in this folder.
3. Run `pip install -r requirements.txt`.
4. Set `ANTHROPIC_API_KEY` to enable AI test generation and Ask Om.
5. Optional: set `TWILIO_SID`, `TWILIO_TOKEN`, and `TWILIO_FROM` for SMS OTP.
6. Run `streamlit run app.py`.

Without Twilio, a development OTP is displayed in the app. This is for local testing only.
For admin access, set both `ADMIN_EMAIL` and `ADMIN_PASSWORD` as environment variables.
Do not deploy development OTP mode or a weak admin password publicly. Use HTTPS and a managed secrets
store for deployment. SQLite is intended for a small single-instance deployment; use a managed
database for a larger multi-user production service.
