# ASAN SI MAAM

**Tagline: Nasaan si Ma'am? Alamin bago ka pumunta.**

Teacher consultation and booking system para sa **VSU Alangalang**.
Hindi na sayang ang oras ng student — alam na niya kung available ba
si Ma'am o Sir bago siya pumunta sa faculty.

## Ano ang ginagawa nito?

- **Student** — mag-login gamit ang student number, makita ang mga
  teacher at ang live status nila (Available, In Class, Busy, Out),
  at mag-book ng consultation.
- **Teacher** — mag-register gamit ang VSU email at employee ID,
  mag-set ng status at consultation hours, mag-approve o mag-decline
  ng mga booking.
- **AI Admin** — awtomatikong nagve-verify ng teacher registration,
  nagpapaalala, at nag-a-auto-decline ng mga booking na walang sagot
  sa loob ng 24 oras. Walang human admin na nag-a-approve araw-araw.
- **Super Admin (VSU IT staff)** — pang-override lang: nire-review
  ang mga na-flag na registration at tinatanggal ang mga pekeng
  account.

## Paano gumagana ang AI Admin?

1. **Verification ng teacher registration** — chine-check nito ang
   tatlong bagay:
   - VSU email ba (`@vsu.edu.ph`)?
   - Tama ba ang format ng employee ID (5 karakter pataas, letra,
     numero, o hyphen lang)?
   - May duplicate na ba (email o employee ID)?
2. Pag pumasa, **matik nang nasa teacher list** ang teacher, na may
   default status na **Out** at default consultation hours na
   **Mon–Fri, 1:00–4:00 PM**.
3. Pag bumagsak, **re-reject** ang registration at **ifa-flag** ito
   para sa super admin review.
4. **Auto-decline sweep** — tuwing may magbubukas ng kahit anong page,
   chine-check ng AI Admin ang mga Pending booking na mahigit 24 oras
   nang walang sagot. Ini-decline niya ang mga ito (dahilan:
   "Auto-declined by AI Admin: no response within 24 hours") at
   nino-notify ang student para makapag-book siya sa iba.
5. **Notifications** — in-app notifications lang ito (walang totoong
   email na ipinapadala, kasi walang email server). Makikita ito ng
   student at teacher sa Notifications page nila.
6. Pag lumipas na ang oras ng isang Approved na consultation,
   lalabas sa teacher dashboard ang **"Mark as Done"** prompt.

## Paano patakbuhin (Windows)

```bash
cd asan-si-maam
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Tapos buksan mo sa browser: **http://127.0.0.1:5000**

Sa unang pagtakbo, awtomatikong gagawa ang app ng bagong database
(`consultease.db`) na walang laman, maliban sa super admin account.

## Default Super Admin login

- **Username:** `admin`
- **Password:** `admin123`

> **BABALA:** Palitan mo ang password na ito bago mo i-deploy nang
> totoo! Nasa `app.py` ang `ADMIN_PASSWORD`. Huwag mong i-upload ang
> database o ang `.env` file sa GitHub.

## Step-by-step na test (buong flow)

1. Buksan mo ang http://127.0.0.1:5000 at mag-login bilang super admin
   (`admin` / `admin123`) — makikita mo ang Admin Panel na walang
   laman pa.
2. Mag-logout ka, tapos mag-register bilang **Teacher**:
   pangalan `Maria Santos`, employee ID `VSU-1001`, department
   `Information Technology`, email `maria.santos@vsu.edu.ph`,
   password `teacher123`.
3. Dapat may lumabas na "Na-verify ka na ng AI Admin!" — ibig sabihin,
   awtomatikong nasa teacher list na siya.
4. Mag-login bilang si Maria, at i-set ang status niya sa
   **Available** (Dashboard → baguhin ang status, o Availability).
5. Mag-logout ka, tapos mag-register bilang **Student**: pangalan
   `Joshua Jay Castino`, student number `25-1-00418`, email
   `joshua@vsu.edu.ph`, password `student123`.
6. Mag-login bilang student, pumunta sa **Teachers**, at makikita mo
   si Maria Santos na **Available**, kasama ang consultation hours
   niya (Mon–Fri, 1:00–4:00 PM).
7. Pindutin mo **Mag-book ng Consultation**, pumili ka ng date
   (bukas, weekday) at oras na **2:00 PM**, purpose
   **Ask a question**, tapos i-book mo.
8. Mag-logout ka at mag-login bilang si Maria. Sa **Bookings**,
   makikita mo ang booking ni Joshua — pindutin mo **Approve**.
9. Mag-logout ka at mag-login bilang student. Sa **My Bookings**,
   makikita mong **Approved** na ang booking mo, at may notification
   ka rin.
10. Subukan mo rin ang mga ito:
    - Mag-register ng teacher gamit ang **gmail** address — dapat
      ma-reject at ma-flag.
    - Mag-book ng **labas sa consultation hours** (hal. 8:00 AM) —
      dapat ma-reject.
    - Mag-book ng **parehong oras** nang dalawang beses — dapat
      ma-reject ang pangalawa.

## Sample data (optional lang)

Kung gusto mong subukan na may laman na agad:

```bash
python seed_sample.py
```

Magdadagdag ito ng 2 sample teacher, 1 sample student, at 1 sample
booking. **Hindi ito awtomatikong tumatakbo** — ikaw lang ang
magpapatakbo nito kung gusto mo.

Para burahin ang sample data, i-delete mo lang ang file na
`consultease.db` at patakbuhin mo ulit ang `python app.py` — bagong
malinis na database ang gagawin, na super admin lang ang laman.

## Mga file

- `app.py` — buong Flask app: routes, AI Admin, database
- `templates/` — lahat ng HTML page
- `static/css/style.css` — blue and white theme, responsive sa phone
- `seed_sample.py` — optional sample data lang
- `requirements.txt` — Flask lang
- `README.md` — itong file na ito
