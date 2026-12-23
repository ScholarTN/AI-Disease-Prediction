# HealthAI: diabetes risk checker

Patients enter a few measurements and get a rule-based risk level; doctors see results across patients.
It is a screening guide, not a medical device or a diagnosis.

- `Disease-Prediction-AI/backend`: Flask API, which also serves the website
- `Disease-Prediction-AI/frontend`: the website, installable as a phone app (PWA)
- `mobile`: Android app (Capacitor) wrapping the same frontend

## Run locally

```bash
cd Disease-Prediction-AI/backend
pip install -r requirements.txt
export MONGODB_URI='mongodb+srv://...' ADMIN_EMAIL='you@example.com' ADMIN_PASSWORD='at-least-16-characters'
python app.py   # open http://127.0.0.1:5050
```

Tests: `pip install -r requirements-dev.txt && python -m pytest`

## Deploy (Render)

1. In MongoDB Atlas, set a **new** database password (the old one was public) and allow Render under Network Access.
2. In Render choose New > Blueprint, pick this repository, and enter `MONGODB_URI` and `ADMIN_EMAIL`.
3. Render generates `ADMIN_PASSWORD`; read it under the service's Environment tab.

## Doctors

Only doctors on your approved list can sign up or log in. Everyone else registers as a patient.

1. Open `/admin` on your site and log in with `ADMIN_EMAIL` and `ADMIN_PASSWORD`.
2. Add the doctor's name and email. The system creates their doctor ID; send it to them privately.
3. The doctor registers once in the Doctor Portal with that email, that ID and a password they choose.
   Every login needs all three to match.

**Block** ends a doctor's access immediately. **New ID** replaces the ID and makes the doctor sign up again,
which is also how to handle a forgotten password. Doctor accounts from before this list existed do not work
until you add them.

## Phone app

**Any phone:** open the site, then "Add to Home screen" (Chrome) or Share > "Add to Home Screen" (Safari).

**Android APK:** set the GitHub Actions variable `API_BASE` to the site address and run the
"Tests and Android app" workflow; the APK is under Artifacts. Without `API_BASE` the app asks for the
address on first launch. To build it yourself (needs JDK 21 and the Android SDK):

```bash
cd mobile && npm ci && API_BASE=https://your-app.onrender.com npm run sync
cd android && ./gradlew assembleDebug
```

For a public release, sign with your own key: set `KEYSTORE_FILE`, `KEYSTORE_PASSWORD`, `KEY_ALIAS` and a
rising `VERSION_CODE`, then run `./gradlew bundleRelease` (Play Store) or `assembleRelease` (APK).
Keep that key safe and out of git: updates must use the same one.
