# UI / UX — WhatsApp AI Employee OS

> **Status:** v3.0 · 22 Dec 2026 · **Product:** `prd.md` v2.5 · **Technical:** `trd.md` v3.5 · **Data:** `database.md` v3.5
> **v2.9 badlav (21 Dec 2026, problems pack P1–P14 + G1–G8):** (1) **Login generic branding pakka (P11):** login se pehle business ka naam **nahi** dikhega — generic "AI" mark + "WhatsApp AI Employee OS ka dashboard" (preview S-1 ka GS/naam wala chehra is ek jagah jaan-bujh kar peeche hai; suraksha > hu-bahu). Username case/space tolerant hai ("Owner "/"OWNER" chale), galat password ka jawab wahi ek generic. (2) **Signup + onboarding flow (P12/P13):** website ka root `/` → login page; login ke neeche **"Naya setup shuru karo"** → account banao → S-0 wizard; onboarding adhura ho to har login par wizard wahi se aage, complete ke baad seedha home. v2.8 ka "public signup nahi banega" faisla is pack me badla gaya hai (rate-limit + mazboot password ke saath). S-0 ab preview jaisa hu-bahu hai (neeche S-0 dekho). (3) **Notification center (P10, nayi screen S-12):** bell ab Approvals nahi, Notifications page kholta hai; badge = na-dekhi hui (unseen) ginti DB se. (4) **More menu groups (P9):** Roz ka kaam / Jaanch / Account; owner-only rows staff ko dikhti hi nahi (server gate bhi hai); gear icon = **Settings** (More sirf bottom nav se). (5) **Staff ka ek hi ghar (P7/P8):** Services page par har service ke neeche staff chips (read-only) + "Staff jodo" shortcut; staff badalna (services, band karna) sirf Settings me. Staff row me service chips + timing line DB se. (6) **Custom calendar (P6):** sab date/time inputs par theme-matched apna picker — native popup kahin nahi. (7) **Bhasha do alag cheezein (P4 + P14):** bot customer ki bhasha mirror karta hai (settings me "Jawab ki bhasha" **hat gayi**); dashboard app ki apni bhasha per-admin setting hai (S-11 "App ki bhasha": Hinglish default / English / Hindi). (8) **"Khaas chhutti (tarikh)" (P1):** band-din section ka naam saaf; hafte ka band din Working Hours se dikhta hai. (9) **High discount double-confirm (G6):** 50% se zyada discount approve karne par extra confirm server par bhi zaroori hai.
> **v2.8 badlav (21 Dec 2026):** Login (S-1) pakka hua — input icons (user/lock), password dikhane wala eye button (`aria-pressed`), "Signed in rakho" checkbox (7 din; bina tick ke 60 minute), button loading state ("Login ho raha hai…", double submit band), galat login par shake + error sound (§5.1). Rate limit par saaf sandesh: "Bahut zyada koshish ho gayi. 15 minute baad dobara try karo." Preview ka OTP-reset vaada **nahi** banega — hint sach wala hai (owner Settings se dashboard access ka password badal sakta hai). S-11 me **Dashboard access** section joda: owner team login banata hai, password badal sakta hai aur access hata sakta hai; staff ko owner-only buttons dikhte hi nahi, sach line dikhti hai (asal rok server par 403 hai — role matrix `api.md` §5.2). Google/Apple login, "Email or phone" field aur public signup page **nahi** banenge (List A — wajah `api.md` v1.5).
> **v2.7 badlav (20 Dec 2026):** Reality sync — (1) RAG source ab customer ko **nahi** dikhega (server-side only; purana "source line" niyam hata diya — phone test se verified). (2) M6 ab steps me hai (`m6-plan-v1.md`): Step 1 customer WhatsApp experience (tappable slots + preview parity), Step 2 Admin Dashboard ke 11 screens real APIs par. Dono ka proof preview se match karta asli screenshot hoga. (3) Slot-bhara niyam pakka: dusre staff par wahi time ya nearest alternative, pending confirm ke saath.
> **v2.6 badlav (19 Dec 2026):** Sirf ek shabd badla — document delete par chunk ab **vector index** se hatenge (cloud par Pinecone, local par Qdrant). Screens aur flows me koi badlav nahi.
> **v2.5 badlav (17 Dec 2026):** **Animation + Sound system** joda gaya — sirf **Admin Dashboard** ke liye (user: "admin dashboard mai use karna hai"). Demo pehle dikhaya gaya, user ne pasand karke preview me lagane ko kaha. 8 sounds (nayi booking, message, success, approval, handoff, error, order, subah report) + transitions (toast, modal, page slide, skeleton, approval check/shake, count-up, badge bounce, voice waveform) — poori spec Section 5.1 me, controls S-11 me. **WhatsApp chat ke sound/animation hum nahi badal sakte** — wo WhatsApp/Meta ke apne hote hain; customer surface par koi sound/animation code nahi jayega.
> **v2.4 badlav (17 Dec 2026):** Type-consistency fix — TRD §10.1 template table hi ekmatra sach hai: S-3 ka naam type se badlega (Salon = **Bookings**, Kirana = **Orders**, Clinic = **Appointments**, Coaching = **Admissions**), aur S-2/S-3/S-4/S-5/S-7 ke labels + demo rows bhi type ke hisaab se badlenge. Pehle ye file S-3 ko sirf "Bookings" kehti thi aur preview me Kirana par bhi salon wali booking rows dikhti thi — dono TRD se mismatch the, ab sync hain. WhatsApp customer flows aur Test Chat salon demo hi rahenge (S-0 wala niyam).
> **v2.3 badlav (17 Dec 2026):** Docs sync — onboarding/price-draft ke niyam ab PRD §7.11, TRD §10.1, database §3.5 aur api §5.11 me pakke hain; is file ke references wahi point karte hain. S-8 upload par kind choose (Price list/Policy/FAQ/Menu) joda gaya.
> **v2.2 badlav (17 Dec 2026):** IA placement patch (S-2 Documents strip + shortcuts, S-10 Services & Price, Working Hours sirf S-11, More menu order) aur **S-0 Onboarding** joda gaya — user ne pakda tha ki business type choose karne ka option preview me tha hi nahi, jabki customization ki kahani wahi se shuru hoti hai. S-11 Business Profile me Business Type selector bhi aaya.
> **v2 badlav:** Salon demo copy, slot buttons, Confirm step, opt-out, dashboard-first report, Services screen (S-10).
> **v2.1 badlav (UI preview final se sync, 17 Dec 2026):** Light-blue design FINAL lock (Section 5); preview ke **17 screens** (6 WhatsApp flows + S-1…S-11 + Test Chat) is file me spec ban gaye — **Photo flow, memory greeting, guardrail copy, AI Cost card, Sheet/Calendar sync status, live approval counters, har flow me AI disclosure**. Preview aur ye file ab ek hi sach bolte hain; coding isi file se hogi, preview sirf dikhawa hai.
> **Restore:** 17 Dec 2026 ko trash se restore hui (user ke kehne par). S-11 Settings verdict: sahi hai.
> **Note:** Tumne `u.md` likha tha — ye wahi **UI/UX design file** hai, standard naam `ui.md` rakha hai.
> **Niyam:** Is file me jo screen/message nahi hai, AI use invent nahi karega. Nayi screen chahiye to pehle ye file update hogi.

---

## 1. UI kahan-kahan hai (4 surfaces)

| # | Surface | Kaun use karega | Phase |
|---|---|---|---|
| 1 | **WhatsApp Chat** (asli product UI) | Customer | P2 |
| 2 | **Admin Dashboard** (FastAPI pages) | Admin | P3 |
| 3 | **Test Chat Page** (`/chat/stream`) | Tum (demo/test ke liye) | P1 (M2) |
| 4 | **Document Upload** (dashboard ke andar) | Admin | P2–P3 |

**Sabse zaroori baat:** Customer ke liye koi alag app/website nahi hai. **WhatsApp hi UI hai.** Isliye WhatsApp ke message ka design hi product ka design hai.

---

## 2. WhatsApp UX — Customer ko kya dikhega

### 2.1 Tone aur bhasha

- **Bot customer ki bhasha mirror karega (P4, v2.9):** customer Hinglish me likhe to Hinglish jawab, English me likhe to English, Hindi (Devanagari) me likhe to Hindi. Pehchan: Devanagari akshar → Hindi; English-heavy (Hindi shabd na ke barabar) → English; warna Hinglish (default). Settings me "Jawab ki bhasha" wali setting **nahi hai** — bhasha customer se aati hai, owner ke toggle se nahi. Deterministic jawab (greeting, price, slot, confirm, booking ho gayi, cancel, band din, handoff) teeno bhashaon ke template se aate hain.
- **Friendly Hinglish (default)** — jaise ek achha staff bolta hai. Shuddh/formal Hindi nahi, pure English bhi nahi.
- Common English words waise ke waise: *booking, slot, price, report, confirm*.
- Jawab **chhota** — ek message me ek baat. Lambe paragraph WhatsApp par nahi padhe jate.
- Agent apne aap ko **business ka staff** batayega; poochhne par sach bolega ki wo AI assistant hai. Insaan hone ka jhooth nahi.

### 2.2 Message ke niyam

| Niyam | Matlab |
|---|---|
| **Pehle text, voice tabhi jab customer voice me poochhe** | Cost control — Sarvam par bina wajah paisa nahi |
| **RAG source customer ko nahi dikhega** | Source (document/chunk) sirf server-side traces/logs me rahega. Jawab saaf text me jayega — "(Source: …)" jaisi line **mana** hai (20 Dec 2026 phone test se verified) |
| **Price kabhi invent nahi** | Document me na mile to handoff wala message (2.3) |
| **Booking confirm par poori detail** | Naam, service, date, time — ek message me |
| **Booking se pehle Confirm maango** | Summary dikha kar explicit "Confirm" — bina confirm booking nahi |
| **Slot choice buttons/list se** | 2–3 real slots reply buttons me; 3 se zyada hon to tappable list message me (max 10 rows); saare slots ek lambe text me likhna **mana** hai — user ke paas lamba text padhne ka time nahi hota (user ki 2026-12-19 ki shikayat) |
| **Preview parity (M6 proof)** | Customer ka WhatsApp UI Preview (`whatsapp-ai-employee-os-ui-preview`) ke customer-flow jaisa dikhna chahiye — greeting, slot choice, confirm, booking confirmation. M6 me ye tabhi pura mana jayega jab asal WhatsApp screenshot preview se match kare (checklist M6 line, user ka 2026-12-19 ka faisla; 20 Dec 2026 ko user ne dono — customer experience aur Admin Dashboard — preview jaise hi maange). M6 steps (`m6-plan-v1.md`): **Step 1** customer experience (tappable slots Meta interactive list se), **Step 2** dashboard ke 11 screens. 20 Dec 2026 ki asal haalat: booking + hardening live hai aur phone tests pass hain, lekin slots abhi text me aate hain — tappable list Step 1 me banegi |
| **Slot bhara ho to dusra time** | "Nahi hoga" bolkar baat khatm nahi — pehle dusre staff par wahi time, warna nearest khaali time, pending confirm ke saath suggest karo (✅ 20 Dec 2026 live) |
| **Ambiguous date confirm karo** | "Friday" bole to poori date bol kar confirm karo |
| **Approval baki ho to sach batao** | Customer ko lage nahi ki kaam pakka ho gaya |
| **24-hour window ke bahar free-form message nahi** | Sirf approved template; demo me template dry-run hai, paid send nahi |
| **Opt-out ka samman** | "STOP" / "band karo" par proactive messages band |
| **Unsupported type** | Video/sticker/location aaye to politely text/voice maango |
| **Har flow me AI disclosure** | Pehle message me saaf: ye **AI assistant** hai. Insaan hone ka jhooth kabhi nahi (preview final me har flow me hai) |
| **Weekday date se compute karo** | Weekday haath se hardcode karna **mana** hai — date se calculate hoga (preview me "Friday, 19 Dec" galat tha; 2026 me 19 Dec **Saturday** hai) |
| **Guardrail par sach bolo** | Dusre customer ka data maange to saaf mana; bada discount/riski kaam maange to approval queue ki baat sach-sach batao (copy 2.3 me hai) |
| **Sync ka jhooth nahi** | Sheet/Calendar sync line tabhi dikhegi jab sync sach me on ho (P1, Phase 3); sync off ho to line gayab, "Synced" ka jhootha daava nahi |

### 2.3 Message copy (v1 draft — `{...}` wali jagah data se bharegi)

**Greeting (pehla message, AI disclosure ke saath):**
> Namaste! Main {business_name} ka AI assistant hu. Booking, price ya koi sawal ho to yahin likh dijiye — voice note bhi bhej sakte hain.

**Returning customer — memory greeting (Phase 2 memory se, sirf apna data):**
> Namaste {customer_name} ji! Last time aapko {last_service} bahut pasand aaya tha. Aaj kya karwana hai?
> *(Pasand sirf usi customer ke apne record se aayegi; dusre ka data kabhi nahi — guardrail copy neeche hai)*

**Photo samajhna (service/style photo, Phase 2 image handling):**
> Photo mil gayi. Ye {style_name} lag raha hai — {service} ₹{price}, {duration} minute. Slot dekhoon?
> *(Price aur time **services table** se aayenge, photo se invent nahi honge; pehchan pakki na ho to do option do ya handoff karo. Uske baad wahi slot → summary → Confirm wala rasta chalega)*

**Guardrail — dusre ka data maange to:**
> Maaf kijiye, kisi aur customer ki jaankari main nahi de sakta. Aapki apni booking ya price me madad kar dun?

**Guardrail — bada discount / risky kaam maange to:**
> Ye wala faisla admin ki approval se hoga. Maine aapki request bhej di hai — approval milte hi yahin bata dunga.
> *(Customer ko lage nahi ki discount pakka ho gaya; kaam S-4 Approvals queue me jayega)*

**Price/sawal ka jawab (RAG, source ke saath):**
> {jawab}
> _Source: {document_title}_

**Jawab na mile (handoff):**
> Iska pakka jawab mere paas nahi hai. Maine aapka sawal team ko bhej diya hai — wo jald jawab denge.

**Slot bhara hai:**
> {date} ko {time} wala slot bhara hai. Ye time khaali hain: {slot_list}. Kaunsa chalega?
> *(Slots reply buttons me jayenge)*

**Booking summary — Confirm maango:**
> Booking pakki karun?
> Service: {service} · Date: {date} · Time: {time} · Price: ₹{price}
> "Confirm" dabaiye, ya time badalna ho to bata dijiye.

**Booking confirm (DB commit ke baad hi):**
> Booking pakki ho gayi hai.
> Naam: {customer_name}
> Service: {service}
> Date: {date} · Time: {time}
> Kuch badalna ho to yahin bata dijiye.

**Slot beech me chala gaya:**
> Maaf kijiye, wo slot abhi book ho gaya. Ye time khaali hain: {slot_list}.

**Opt-out confirm:**
> Theek hai, ab main aapko reminder nahi bhejunga. Kabhi booking chahiye ho to yahin message kar dijiye.

**Unsupported type:**
> Ye wala message main samajh nahi paya. Text me likh dijiye ya voice note bhej dijiye, main madad kar dunga.

**Approval baki hai (paise/risky kaam):**
> Aapki request mil gayi hai. Admin ki approval ke baad pakka confirm kar dunga.

**Limit/server busy:**
> Thoda rukiye, main check karke batata hu.

**Reminder (24-hour window ke andar hi):**
> Yaad dilana tha — aapki booking kal {time} par hai. Aana pakka hai na?

**Lead follow-up (customer interest dikhaye to):**
> Dhanyavaad! Maine aapki detail note kar li hai. Team jald sampark karegi.

> **Copy niyam:** Ye copy `prompts/` ya config me rahegi, code me har jagah hardcode nahi hogi. Copy badalna hai to pehle is section me badlo.

### 2.4 Voice UX

- Voice note aaye to pehle **chhota text ack** nahi bhejna hai — seedha kaam karke **voice jawab** bhejna hai (ack extra message = extra cost).
- Voice jawab ke saath wahi baat **text me bhi** jayegi, taaki customer padh bhi sake.
- Common jawab (greeting, booking confirm) ka **TTS audio cache** hoga.

### 2.5 Image UX

- Customer image bheje to agent bolega kya samjha aur kya karega — chup rehna ya andaza lagana mana hai.
- **Service/style photo** (jaise hairstyle ki photo): style pehchano, service + price + time **services table** se do, phir slot buttons. Pehchan pakki na ho to do option do ya handoff karo. Booking wahi Confirm wale raste se hogi (copy 2.3 me hai).
- **Bill/invoice photo:** **Invoice Module (P2, Phase 4)** se pehle sirf ack + handoff hoga — GST fields invent nahi karne hain, aadha kaam nahi chalega.
- Photo ka data bhi customer ka apna data hai — dusre ko kabhi nahi dikhana (guardrail, Section 2.2).

---

## 3. Admin Dashboard — Screens (Phase 3)

**Technology niyam:** Dashboard **FastAPI pages** (server-side HTML) se banege —
asal stack **Jinja2 templates + HTML/CSS + vanilla JavaScript** hai
(`app/templates` + `app/static`, 22 Dec 2026 GitHub check se pakka).
**React abhi nahi** — React tabhi aayega jab dashboard sach me bada ho aur TRD
update ho. Web ko React par shift karna baad ka faisla hai (Prakash, 22 Dec 2026),
abhi M6 isi stack par khatam hoga. Random frontend framework ghusana mana hai.

**Design niyam:**

- **Mobile-first** — admin phone par dekhega.
- **Bada, saaf text** — poori screen ka use, chhota text nahi (tumhari PDF wali pasand yahan bhi lagegi).
- **Hinglish labels, English headings** — admin ko samajh aaye, professional bhi lage.
- Har screen par **empty state** ("Aaj koi booking nahi hai") aur **error state** hoga — khaali safed page kabhi nahi.
- Status rang fixed hain: **Pending = peela**, **Approved/Confirmed = hara**, **Cancelled/Rejected = laal**, **Handoff = neela**.

### Screen list

**S-0 · Onboarding — "Pehli baar setup" (4 step · lagbhag 10 minute · code ya training nahi chahiye)**
- **Kab dikhega (P12/P13):** signup ke turant baad; onboarding adhura ho to har login par wizard wahi se aage badhega; complete ho jane ke baad login seedha S-2 Home par jayega. Owner More menu ke "Setup dobara dekho" se wizard kabhi bhi dobara khol sakta hai. Har step par **"← Peeche"** hai.
- **Step 1 · Business type chuno:** Salon / Kirana / Clinic / Coaching — bade cards, icon + chhoti meta line ke saath (Salon: Service · Slot · Booking; Kirana: Item · Delivery time · Order; Clinic: Service · Slot · Appointment; Coaching: Course · Batch time · Admission). Neeche note card: *"Type chunte hi template taiyaar — engine sab ke liye ek hi hai, sirf config badalti hai, code nahi."* Button: **"Aage badho"**. Type chunte hi **template** set ho jata hai: bechne wali cheez ka naam (service/item), time wali cheez (slot/delivery time), customer ka kaam (booking/order), aur **business ka demo naam + avatar akshar** bhi type ke saath badlega (Salon = Glow Studio Salon · GS, Kirana = Sharma Kirana Store · SK, Clinic = City Care Clinic · CC, Coaching = Bright Future Coaching · BF) — Admin Dashboard ke header aur S-11 Business Profile dono me (login page par nahi — wahan generic branding hai, S-1 dekho). Asli product me ye naam Admin apna likhega; preview me template naam dikhega taaki type badalna aankh se dikhe. Demo default: **Salon**. WhatsApp wale salon demo flows salon hi rahenge (wo customer-side demo hai).
- **Step 2 · Price list dalo:** file card + **"File chuno"** + **"Baad me dalunga"**. Note: *"Bina price list ke AI price nahi bolega — seedha handoff karega."* Upload S-8 Documents wali pipeline se jata hai (Processing → Ready).
- **Step 3 · Draft check karo:** AI price list se **draft price table** banata hai (service/item, price, duration/weight). Note: *"PDF se price auto-live kabhi nahi..."* Button: **"Confirm karo — price live karo"**. Confirm ke baad hi live hoga, purana version apne aap band.
- **Step 4 · WhatsApp jodo:** WhatsApp number + **Pending** badge (jab tak connect na ho). Setup sach me pura ho tabhi line dikhegi: *"Setup ho gaya — AI employee taiyaar hai. Test message bhej diya gaya hai."* (jhootha vaada nahi — sirf jab `wa_connected` sach ho). Buttons: **"WhatsApp connect karo"** + **"Dashboard kholo — Aaj ka Din"**. Go-live checklist isi Step 4 ke andar hai (S-0 ka chehra pehle, checklist uske andar).
- Type baad me badalna ho to S-11 Business Profile se badlega; type badle to nayi draft table Confirm karni hogi — jab tak nayi Confirm na ho, purani price table chalti rahegi (aadha badlav mana hai).
- Data: `businesses.type` + template config (TRD §10.1); draft price rows `services.status='draft'` me rahenge — Confirm ke bina agent kabhi nahi bolega (niyam database.md §3.5, endpoints api.md §5.11).

**S-1 · Login**
- Website ka root (`/`) seedha yahin laata hai (P13). Login ke baad JWT token; bina login koi dashboard page nahi khulega. Onboarding adhura ho to login ke baad S-0 wizard khulega, warna S-2 Home (P12).
- **Generic branding (P11 faisla, v2.9):** login se pehle business ka naam **kabhi nahi** dikhega — generic **"AI" mark** + **"WhatsApp AI Employee OS ka dashboard"**. Wajah suraksha hai: bina login koi bhi page khol kar salon ka naam nahi jaan sakta. Preview S-1 ka GS/business-naam wala chehra is ek jagah jaan-bujh kar peeche hai. Business ka naam login ke baad header me dikhega.
- Fields: username, password. Username par aage-peeche space ya bada akshar ("Owner ", "OWNER") chalega — server strip + case-insensitive milata hai. Galat par saaf error: "Password galat hai, dobara try karo." — username sahi ho ya galat, jawab ek hi (koi leak nahi).
- **Design:** form block screen ke beech me (upar chipka nahi, neeche khaali nahi); gradient mark 56px (neela gradient `#1d7fe0→#38bdf8`, radius 16px) par "AI" akshar. Focus ring patli 2px, placeholder halka.
- **Input icons:** username par user icon, password par lock icon (Pure UI — sirf dikhane ka tareeka, koi data-claim nahi). Inputs par `autocapitalize="none"`, `autocorrect="off"`, `spellcheck="false"`, `enterkeyhint` lage hain (phone keyboard username bigade nahi).
- **Password eye:** password dikhane/chhupane ka button, `aria-pressed` ke saath (Pure UI).
- **"Signed in rakho" checkbox:** custom 22px box; tick ho to login 7 din rahega, bina tick ke 60 minute. Label me chhoti chetaavni: *"Sirf apne phone par"* (7 din ka token shared device par risky hai). Default chhota hai, lamba samay sirf owner/staff ke apne tick par (server behavior — `api.md` §5.2).
- **Button loading:** dabane par "Login ho raha hai…" aur button band (double submit nahi hoga).
- **Error:** shake + error sound (§5.1 ka error sound hi, naya sound nahi), error par `role="alert"`. Rate limit (5 galat koshish/15 min) par sandesh bache samay ke saath: "Bahut zyada koshish ho gayi. {n} minute baad dobara try karo."
- **Session khatam:** login expire hokar yahan aaye ho to upar saaf line dikhegi — "Session khatam, dobara login karo." Login ke baad wahi page khulega jahan se aaye the (sirf dashboard ke andar ka raasta; bahari link kabhi nahi).
- **Autofocus** username field par hai; `autocomplete="username"` / `"current-password"` dono lage hain.
- **Placeholder:** "Username likho" — asal username jaisa nahi dikhega.
- **Hint sach wala hai:** "Password bhool gaye to owner se sampark karo — owner Settings se dashboard access ka password badal sakta hai." OTP/reset ka vaada nahi hoga kyunki wo backend me hai hi nahi. Forgot-password link, Google/Apple button, "Or continue with" divider — **nahi banenge** (List A).
- **"Naya setup shuru karo" (P12/P13):** form ke neeche saaf link — naya owner yahan se account banata hai (business naam + username + password do baar), phir S-0 wizard khulta hai. Signup page bhi generic branding par hai. Duplicate username par saaf error, koi leak nahi.

**S-2 · Aaj ka Din (Home)**
- **App bar:** gear icon = **Settings** (S-11) — More menu sirf bottom nav se khulta hai (P9c). Bell icon = **Notifications** (S-12); badge = na-dekhi hui (unseen) notifications ki ginti, DB se sach (P10).
- Upar 3 number: **Aaj ki booking/order/appointment/admission** (label type se — TRD §10.1), **Pending approval**, **Garam lead**. Upar wala number aur neeche wali list **hamesha match** karenge (stat 8, list 4 + "+4 aur" — ye galti preview me pakdi gayi thi, dobara nahi).
- Neeche aaj ki list: time, customer naam, service/item/course, status — rows bhi type ke hisaab se (Kirana par order rows delivery time ke saath, salon wali booking rows nahi). Koi row aadhi kati nahi dikhegi.
- **Documents status strip:** "Documents: {ready} Ready · {processing} Processing" — tap par S-8 khule. Processing 10 minute se zyada atke to strip amber/laal warning dikhaye (failed ingestion chhupa nahi rahega).
- **2 shortcut cards:** "Price badlo" (→ S-10) aur "Document dalo" (→ S-8). Bottom nav me naye tab nahi — 5 tab pehle se full hain; ye dono kaam 2 tap me honge.
- Chhoti **cost strip**: "Aaj ka AI kharcha ₹{cost} · ₹{per_conversation}/conversation" (poora card S-7 me hai).
- Sync on ho to chhoti **sync line**: "Sheet: Synced · {time} pehle" (P1; off ho to line nahi).
- Data: `GET /admin/bookings`, `GET /admin/approvals`, `GET /admin/leads`.

**S-3 · Bookings / Orders / Appointments / Admissions (naam type se, TRD §10.1)**
- Date chuno → us din ki bookings/orders/appointments/admissions. Status badlo: confirm / cancel. Date label aur din chips me count wala shabd bhi type se badlega ("8 orders", "8 appointments").
- **Custom calendar (P6):** date tap karne par browser ka native popup **kabhi nahi** — dashboard ke theme jaisa apna calendar khulega (wahi font/rang/golai/shadow; brand-blue selected din, aaj par outline, dusre mahine ke din halke, band din nishan ke saath). Mobile par bottom-sheet, bade tap cells; "Chuno" button, bahar tap/Esc par band. Reschedule aur Settings ke time inputs par bhi compact custom time picker (samay ki list) hai. Form me value `yyyy-mm-dd` hi jati hai — server side kuch nahi badla. Yehi picker saare date inputs par hai (bookings filter, reschedule "Naya din", band-din tareekh, report range).
- Har row par customer ka phone (tap par WhatsApp khule — baad me, P3 ke baad).
- Sync on ho to upar status: "Google Sheet: Synced · {time} pehle / Calendar: Synced" (P1, one-way Postgres → Sheet; sync fail ho to sach dikhao, purana "Synced" nahi).

**S-4 · Approvals (sabse zaroori screen)**
- Pending kaam ki list: kya kaam, kis customer ka, kitna paisa/risk.
- Do button: **Approve** / **Reject**. Dono par confirm poochho ("Pakka?").
- Approve hote hi customer ko confirmation message jayega (system bhejega, admin ko nahi bhejna padega).
- **Live counters niyam:** Approve/Reject hote hi bell badge, pending count aur S-2 ka pending number **usi pal ghatenge** — static counter mana hai (preview final me 2→1 verified hai).
- **Bada discount double-confirm (G6):** 50% se zyada discount wale card par laal warning ke saath extra confirm lagega ("pakka? itna bada discount") — bina confirm ke Approve server par bhi nahi chalega (sirf dashboard ki warning suraksha nahi hai). Reject par confirm nahi chahiye.

**S-5 · Leads**
- Lead list score ke saath; **garam lead** upar, alag rang me.
- Har lead: naam, interest, score, stage, kab aaya.

**S-6 · Conversations / Handoff**
- Handoff wali conversations: customer, reason, aakhri messages.
- Admin yahan se **reply** bhi bhej sakta hai; handoff ke dauraan bot pause rehta hai. "Resolve" karne par bot resume hota hai.

**S-7 · Report**
- Date range → booking/order/appointment/admission count (label type se), lead count, hisaab summary (SQL GROUP BY se). Top list bhi type ki cheezein dikhayegi (Kirana par items, Coaching par courses).
- **AI Cost card:** aaj ka kul kharcha, conversation count, **₹/conversation**, avg jawab time aur p95 latency, chhota din-bhar ka chart. Data `usage_log` + Langfuse trace se aayega (`trd.md` observability); demo me seed data chalega, lekin card par number hardcode nahi hoga.
- **Report ka P0 ghar dashboard hai.** WhatsApp par report tabhi jayegi jab admin ka 24h window khula ho, warna approved template (P1, dry-run pehle). n8n yehi report roz subah bhejega jab template ready ho.

**S-10 · Services & Price**
- Services ki list: naam, duration, price — add/edit/band karo. **Price ka sach yahi table hai**, document nahi.
- **Price badalna (roz ka kaam):** price par tap → naya price likho → Save. Save hote hi naya price live, safalta sandesh dikhe ("Naya price live ho gaya"). **Nayi service jodo** button bhi yahi hoga.
- **Offer price:** har service par offer lag sakta hai (purana price kata hua, offer price bada dikhe). Offer band karne par **ek tap me purana price wapas**. Bade discount par S-11 wali approval limit (₹500) lagegi.
- **Type ke hisaab se naam (poora dashboard, TRD §10.1 table):** Kirana par ye screen **Items & Price** (item, weight, price), S-3 **Orders**, slot ki jagah **delivery time**; Clinic par S-3 **Appointments**; Coaching par ye screen **Courses & Fees** aur S-3 **Admissions**. Sirf naam nahi — S-2/S-3/S-4/S-5/S-7 ke labels, demo rows, sync line aur S-8 policy document ka naam bhi type se badlenge (S-1 login generic hai — wahan business naam aata hi nahi, P11). Ye sab template config se badlega, alag screen nahi banegi. WhatsApp customer flows salon demo hi rahenge.
- **Staff chips (P8 Option B):** har service ke neeche chhote chips — "ye service kaun karta hai" (DB `staff_services` se, read-only). Alag Staff list yahan **nahi** hai. Owner ko **"Staff jodo"** shortcut dikhega jo seedha Settings ke staff section par le jata hai (`/dashboard/settings#staff`); staff login ko ye button nahi dikhega. Staff badalna (services, timing, band karna) sirf S-11 me hota hai — dekhna har jagah, badalna ek jagah. Dukaan ke open/close hours yahan **nahi** honge — wo sirf S-11 Settings me hain. Slot dukaan hours ∩ staff shift ∩ service-mapping se banta hai (niyam `trd.md` me hai, UI me do jagah nahi likha jayega).

**S-8 · Documents**
- Document upload par **kind choose** hoga: *Price list / Policy / FAQ / Menu* (chips) — `price_list` chune par hi price draft banege (`documents.kind`, api.md §5.8). Status dikhe: *Padh raha hai / Taiyaar hai / Fail*. **User ko "chunk", "RAG", "index" shabd kabhi nahi dikhenge** — Ready ka matlab user ki bhasha me: "AI ne padh liya hai".
- Document list: naam, kab upload hua, status. **Purana version list me "Band hai" state ke saath dikhega** ("AI isse jawab nahi deta") — sirf note me likhna kaafi nahi, band version aankh se dikhna chahiye.
- **Price list wale document par "Price draft dekho" action:** nayi price list Ready hote hi draft price table khule (S-0 Step 3 jaisa) — Admin Confirm kare to S-10 ke price update hon aur purani list band ho. **PDF se price auto-live kabhi nahi.**
- Document delete karne par uske chunk vector index se bhi hatenge — aadha delete mana hai. (Ye andar ki baat hai, user ko sirf "document hat gaya" dikhega.)

**S-9 · Evals (tumhare liye, admin ke liye nahi)**
- Aakhri eval run: total sawal, sahi, galat, handoff.
- Galat jawab wale sawal ki list — sudharne ke liye.

**S-11 · Settings (user: "setting mai kuch kamiya hai", 17 Dec 2026)**
- **Business Profile:** business naam, phone, address — edit ho sake. **Business Type selector:** Salon / Kirana / Clinic / Coaching chips; type badalne par template badlega aur nayi draft price table Confirm karni hogi (S-0 wala niyam — purani table tab tak chalegi).
- **Working Hours:** dukaan ke din-wise open/close time + band din toggle — **sirf yahi jagah hai** (staff shift S-10 me hai, dono alag cheezein hain).
- **Khaas chhutti (tarikh) (P1):** festival/special band tareekhon ki list — heading yahi hai, "Band din" nahi. Neeche saaf line: hafte ka band din (jaise Sunday) Working Hours se aata hai; list khaali ho to DB se "Hafte ka band din: Sunday" dikhega taaki owner ko lage nahi ki Sunday save nahi hua.
- **Staff (P2/P7):** staff ka ek hi ghar yahi hai (section anchor `#staff`). Har staff row me: naam, **service chips** (kaun si service karta hai — tap karke chips select/edit, DB write), **timing line** DB `working_hours` se ("10 AM – 7 PM · Sunday band · break 1–2 PM"), aur **band karo** button (confirm ke saath; asal `active=false` UPDATE — fake button nahi). Naya staff jodna: naam trim + case-insensitive duplicate check ("Mohan pehle se hai"); submit par button band ho jata hai taaki double-tap se duplicate na bane. Per-staff alag shift edit Step 4 ka item hai — abhi timing display hai.
- **Dashboard access (v2.8):** dashboard login wale accounts ki list (username, Owner/Staff, kab bana, **aakhri login kab** — ye jaankari sirf Settings me hai, login page par kabhi nahi). Naam "Dashboard access / Team login" hai — upar wala "Staff" salon ke stylist hain, unse takraav nahi. **Owner** yahan se naya team login bana sakta hai (username + password do baar), kisi ka password badal sakta hai (yahi forgot-password ka asli rasta hai) aur access hata sakta hai (confirm ke saath; apna access delete nahi hota). Staff ko ye buttons nahi dikhte, sach line dikhti hai: "Dashboard access sirf owner sambhal sakta hai." Sach line form ke neeche: "Team login se dashboard use ho sakega. Approvals, price aur settings ke badlav sirf owner karega." Naya business owner S-1 ke "Naya setup shuru karo" se khud account banata hai (P12/P13) — team login usse alag hai: wo maujooda business ke andar owner banata hai.
- **Role ke hisaab se screen (v2.8 + P9b):** staff ko owner-only buttons dikhte hi nahi — Settings ke business badlav, price badalna, document upload, approvals ke faisle wale button staff ke liye gayab hain, unki jagah sach line hai: "Ye badlav sirf owner kar sakta hai." Staff roz ka kaam kar sakta hai: bookings complete/cancel, handoff reply/resolve, apna password badalna, apni app-bhasha badalna (P14). Asal rok server par hai — staff seedha URL khole to bhi owner-only pages (Services, Documents, Report, Evals, Settings, Onboarding) nahi khulenge, `/dashboard` par error ke saath wapas aayega. UI sirf sach dikhata hai, suraksha server par hai.
- **Password badlo (v2.8):** apna password badalna — har logged-in user ke liye hai (owner temporary password set karta hai, isliye staff apna password khud badal sake). Purana password, naya password (kam se kam 8 akshar), dobara wahi. Galat purana password par saaf error. Neeche sach line: "Password badalne ke baad is device ka login chalta rahega; naya login naye password se hoga."
- **Logout** button dabane par hota hai (POST) — koi link/image se logout nahi hoga.
- **WhatsApp Connection:** connected status, number, 24h window sthiti, template approval status.
- **AI Settings:** voice jawab on/off, photo samajhna on/off, auto reminder on/off, customer memory on/off, **discount approval limit** (₹500 se upar admin approval — `approvals` niyam yahi se badlega). **"Jawab ki bhasha" setting yahan nahi hai (P4):** bot customer ki bhasha mirror karta hai — owner ko bhasha chunni hi nahi hai (§2.1).
- **App ki bhasha (P14):** dashboard ke labels/headings ki bhasha — **Hinglish (default) / English / Hindi (Devanagari)**. Ye har admin ki apni pasand hai (`admin_users.ui_language`), isliye staff bhi apni bhasha badal sakta hai (owner-gate nahi). **Bot ki bhasha se alag hai:** ye sirf dashboard ka chehra badalta hai, customer ko jaane wale jawab nahi — wo customer ki bhasha se aate hain (P4). Bhasha badalte hi poora dashboard usi bhasha me dikhega.
- **Notifications:** naya lead alert, handoff alert, roz subah report (9 AM) — on/off.
- **Sound & Animation (v2.5):** Sound on/off toggle (default ON), volume slider, Motion: Full/Kam toggle, aur "Sound suno" test buttons (Booking, Approval, Handoff, Success) — taaki Admin pehle sun kar faisla kare. Neeche saaf note: *"Sound sirf is dashboard me bajega. WhatsApp chat ke sound WhatsApp ke apne hote hain."* Sound band karne par bhi badge/toast/card har event par dikhega (Section 5.1 ka niyam).
- **Data & Safety:** customer data download, demo data reset, privacy note (phone mask).
- **Save bar:** badlav save karne par safalta sandesh; bina save kiye bahar jane par chetaavni.
- Entry: S-2 app bar ka gear icon (gear = Settings, P9c) + bottom nav "More" se.

**More menu (P9, v2.9):** flat list nahi — teen groups, chhote muted labels ke saath:
- **Roz ka kaam:** Handoff Queue (sabse upar, khule handoff ka badge), Services & Price, Documents.
- **Jaanch:** Report, Evals, Test Chat.
- **Account:** Settings, App install, Logout.
- **Role gate (P9b):** Services & Price, Documents, Report, Evals, Settings sirf owner ko dikhenge — staff ko ye rows dikhti hi nahi, aur seedha URL kholne par bhi server `/dashboard` par wapas bhejta hai. Owner ko **"Setup dobara dekho"** link bhi yahin milega (→ S-0).
- **App install row (P9a):** install prompt na ho ya app pehle se install (standalone) ho to poori row gayab — dead button kabhi nahi. iPhone par asli line: "Share → Add to Home Screen".
- **Logout:** alag section me upar divider ke saath, chevron nahi (action hai, navigation nahi); upar ek line "owner · Owner" (DB se username + role — kaun login hai pata rahe). X button pichhle page par le jata hai (history back). Tap par halka press shade (`:active`), "Motion kam" setting ka samman.

**S-12 · Notifications (P10, v2.9)**
- Bell dabane par khulta hai (mobile par poora page, theme-matched). List me asal events: discount approval, handoff, naya lead, nayi booking, failed job/delivery fail — har item: icon, ek line ("kisne kya kiya"), samay ("5 minute pehle"), unread dot.
- Item tap karne par seedha usi cheez par pahuncho (approval card, handoff, lead) — kisi aam page par nahi.
- **Badge niyam:** bell badge = na-dekhi hui (unseen) ginti DB se. Page khulte hi badge saaf (seen), item dabane par read. **"Sab padha"** button sabko read karta hai. Khaali ho to saaf empty state.
- Data: `notifications` table (database.md §3.21). Sound wale toggles (S-11 Notifications) isi center ke saath jude hain. Phone push notification (Web Push) abhi nahi — ye in-app center hai.

---

## 4. Test Chat Page (`/chat/stream`, M2)

- Ek simple page: upar chat box, neeche input. Jawab **streaming** me aata dikhe.
- Kaam sirf itna hai: WhatsApp jodne se pehle agent ko test karna aur demo video me dikhana.
- Is page par koi design sajawat nahi — saaf aur tez. Ye customer ke liye nahi hai.

---

## 5. Design System (dashboard ke liye)

| Cheez | Niyam |
|---|---|
| Layout | Ek column, mobile-first; badi screen par max-width ke saath center |
| Text | Bada body text (kam se kam 16px), heading bold |
| Rang | **Light blue — FINAL** (user: "blue wala done karna tha jo pink ke baad diya tha", 17 Dec 2026): Primary `#1D7FE0`, sky tint `#38BDF8`, heading blue `#14509E`, background `#F5FAFF`, border `#DBEAFE`; app bar safed, dark navy mana; fonts **Playfair Display** (heading) + **Inter** (body); status rang Section 3 wale fixed. Pink aur violet dono try karke reject hue — ab rang final, seedha coding |
| Button | Bade tap target; Approve = hara, Reject = laal, baaki neutral |
| Card | Har booking/lead ek card — naam bada, detail chhoti line me |
| Khali jagah | Page bhara hua lage, lekin cramped nahi — saans lene ki jagah rakho |

**Mana hai:** Random rang, random font, bina wajah animation, chhota text, ek screen par sab kuch thopna.

### 5.1 Animation + Sound — sirf Admin Dashboard (v2.5)

**Seema (pehle ye samjho):** Animation + Sound system **sirf Admin Dashboard** (S-0…S-12 + Test Chat) ke liye hai. WhatsApp customer chat ke sound aur animation **WhatsApp/Meta ke apne hote hain** — hum unhe nahi badal sakte, aur customer surface par koi sound/animation code nahi jayega. Preview ke WhatsApp mockups me jo bubble pop/typing dikhta hai, wo WhatsApp ke asal vyavhaar ki nakal hai, humara product code nahi.

**Sound niyam:**
- Sound sirf **important event** par bajega — har tap/click par nahi.
- Sound **akela signal kabhi nahi** — har sound ke saath badge, toast ya card badlav bhi aayega (phone silent ho to bhi kaam dikhe).
- Sound code se banege (WebAudio synth, 0 KB file) — page halka rahega. Pehla tap sound chalu karega (browser ka niyam — autoplay mana hai).
- Control S-11 me: Sound on/off, volume, Motion Full/Kam (upar S-11 dekho).

| Event | Sound | Saath me kya dikhega |
|---|---|---|
| Nayi booking confirm | Booking ding (do-tone) | Booking card slide-in + count badhe |
| Naya customer message (dashboard par) | Halka pop | Badge bounce |
| Kaam safal (save/confirm/setup) | Success chime | Toast + check animation |
| Approval pending | Approval alert (teen-tone) | Approval card + badge |
| Handoff (customer ko insaan chahiye) | Handoff alert (do-tone urgent) | Handoff card laal kinare ke saath |
| Galti | Halki error buzz | Card shake + saaf error text |
| Naya order / payment | Soft order tone | Order card slide-in |
| Subah ki report ready | Shaant report chime | Report card |

**Animation niyam:**
- Har animation **200–350ms** ki hogi, aur har animation kuch **batayegi** (naya aaya, save hua, galti hui) — sajawat ke liye animation mana hai (upar wala "bina wajah animation" niyam yahi hai).
- Screen badalne par fade/slide; number badalne par count-up; badge badalne par bounce; card judne par slide-in; button dabane par halka press; toast neeche se slide; modal halka scale hokar khule; data aane tak skeleton shimmer (khali screen nahi); approval par check draw, reject par shake; onboarding steps slide; draft table ki rows ek-ek karke (stagger); voice bajte time waveform bars.
- **Motion Kam** (S-11 toggle ya phone ki reduced-motion setting) par sab animation lagbhag turant ho jayegi — jinki motion se dikkat hai, unke liye ye haq hai, option nahi.
- Animation sirf CSS/JS se, koi bhari library nahi — dashboard tez rahega.
- **Tap par 220ms glow** (press glow + ripple, P15), kyunki ye confirm karta hai ki tap register hua — click sound nahi, sirf visual. Active tab ke icon ke peeche pill page load par halka scale/fade-in hoga. Duration `--dur` se bandhi hai; Motion Kam par glow lagbhag turant hoga.

---

## 6. AI Coding ke liye UI niyam

1. Screen sirf is file ki list se banege (S-0 se S-12). Nayi screen = pehle is file me entry.
2. Har screen ka data **API se** aayega (`trd.md` Section 4). HTML me dummy number hardcode karna mana hai — demo data `database.md` ke seed se aayega.
3. Har screen par **loading, empty, error** — teeno state banege.
4. WhatsApp message copy Section 2.3 se aayegi; nayi copy chahiye to pehle yahan likho.
5. Dashboard me **React/Vue/Angular mana hai** jab tak TRD update na ho. FastAPI templates + simple CSS chalega.
6. Approval screen (S-4) bina bane Phase 3 "done" nahi mana jayega — ye product ka dil hai.
7. **Preview final (17 Dec 2026) reference hai, sach nahi:** preview ke 17 screens (6 WhatsApp flows — Booking, Price+Voice, Mushkil cases, Reminder, Order, Photo — S-1…S-11, Test Chat) is file me spec ban chuke hain. Preview me kuch aur dikhe aur is file me na ho, to **ye file jeetegi**; pehle ye file update hogi, phir code.
8. Har button jo dikhe, wo **chalna** chahiye — dead button (dabane par kuch nahi) done nahi mana jayega. Voice play, follow-up slots, Confirm/Time badlo — sab par ye niyam hai.
9. **Animation + Sound sirf Section 5.1 se aayenge** (sirf Admin Dashboard). Nayi animation ya naya sound chahiye to pehle Section 5.1 me likho — wajah ke saath. WhatsApp customer surface par sound/animation code lagana mana hai (wo Meta ka hai).

---

## 7. Open UI Decisions

| # | Sawal | Default |
|---|---|---|
| U-1 | Dashboard ki bhasha | Hinglish labels, English headings |
| U-2 | Business ka logo/naam dashboard par | `{business_name}` text — logo baad me |
| U-3 | Customer ko AI hone ki baat kab bataye | **Greeting me hi saaf disclosure** ("AI assistant") — preview final me har flow me hai; poochhne par bhi wahi sach |

---

*Agli file: `database.md` — ye sab data kahan aur kaise save hoga.*
