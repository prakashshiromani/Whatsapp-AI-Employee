# UI / UX — WhatsApp AI Employee OS

> **Status:** v2.5 · 17 Dec 2026 · **Product:** `prd.md` v2.2 · **Technical:** `trd.md` v3.1 · **Data:** `database.md` v3.1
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

- **Friendly Hinglish** — jaise ek achha staff bolta hai. Shuddh/formal Hindi nahi, pure English bhi nahi.
- Common English words waise ke waise: *booking, slot, price, report, confirm*.
- Jawab **chhota** — ek message me ek baat. Lambe paragraph WhatsApp par nahi padhe jate.
- Agent apne aap ko **business ka staff** batayega; poochhne par sach bolega ki wo AI assistant hai. Insaan hone ka jhooth nahi.

### 2.2 Message ke niyam

| Niyam | Matlab |
|---|---|
| **Pehle text, voice tabhi jab customer voice me poochhe** | Cost control — Sarvam par bina wajah paisa nahi |
| **RAG jawab ke saath source line** | Neeche chhoti line: source document ka naam |
| **Price kabhi invent nahi** | Document me na mile to handoff wala message (2.3) |
| **Booking confirm par poori detail** | Naam, service, date, time — ek message me |
| **Booking se pehle Confirm maango** | Summary dikha kar explicit "Confirm" — bina confirm booking nahi |
| **Slot choice buttons se** | 2–3 real slots reply buttons me; type karne ki majboori nahi |
| **Slot bhara ho to dusra time** | "Nahi hoga" bolkar baat khatm nahi; khaali time suggest karo |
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

**Technology niyam:** Dashboard **FastAPI pages** (server-side HTML) se banege. **React abhi nahi** — React tabhi aayega jab dashboard sach me bada ho aur TRD update ho. Random frontend framework ghusana mana hai.

**Design niyam:**

- **Mobile-first** — admin phone par dekhega.
- **Bada, saaf text** — poori screen ka use, chhota text nahi (tumhari PDF wali pasand yahan bhi lagegi).
- **Hinglish labels, English headings** — admin ko samajh aaye, professional bhi lage.
- Har screen par **empty state** ("Aaj koi booking nahi hai") aur **error state** hoga — khaali safed page kabhi nahi.
- Status rang fixed hain: **Pending = peela**, **Approved/Confirmed = hara**, **Cancelled/Rejected = laal**, **Handoff = neela**.

### Screen list

**S-0 · Onboarding — pehli baar setup (4 step, ~10 minute)**
- **Step 1 · Business type chuno:** Salon / Kirana / Clinic / Coaching — bade cards, ek tap. Type chunte hi **template** set ho jata hai: bechne wali cheez ka naam (service/item), time wali cheez (slot/delivery time), customer ka kaam (booking/order), aur **business ka demo naam + avatar akshar** bhi type ke saath badlega (Salon = Glow Studio Salon · GS, Kirana = Sharma Kirana Store · SK, Clinic = City Care Clinic · CC, Coaching = Bright Future Coaching · BF) — Admin Dashboard ke header aur S-11 Business Profile dono me. Asli product me ye naam Admin apna likhega; preview me template naam dikhega taaki type badalna aankh se dikhe. Demo default: **Salon**. Engine sab ke liye ek hi hai — type sirf config badalta hai, code nahi. WhatsApp wale salon demo flows salon hi rahenge (wo customer-side demo hai).
- **Step 2 · Price list dalo:** apni price list ki PDF ya photo upload karo (S-8 Documents wali pipeline — Processing → Ready). "Baad me dalunga" ka option bhi hoga; bina price list ke AI price nahi bolega, handoff karega.
- **Step 3 · Draft check karo:** AI price list se **draft price table** banata hai (service/item, price, duration/weight). Admin galti sudharta hai, phir **Confirm** dabata hai. **PDF se price auto-live kabhi nahi** — Confirm ke baad hi live hoga, purana version apne aap band.
- **Step 4 · WhatsApp jodo:** number connect + ek test message; safal ho to S-2 Home khule.
- Type baad me badalna ho to S-11 Business Profile se badlega; type badle to nayi draft table Confirm karni hogi — jab tak nayi Confirm na ho, purani price table chalti rahegi (aadha badlav mana hai).
- Data: `businesses.type` + template config (TRD §10.1); draft price rows `services.status='draft'` me rahenge — Confirm ke bina agent kabhi nahi bolega (niyam database.md §3.5, endpoints api.md §5.11).

**S-1 · Login**
- Fields: username, password. Galat par saaf error: "Password galat hai, dobara try karo."
- Login ke baad JWT token; bina login koi dashboard page nahi khulega.

**S-2 · Aaj ka Din (Home)**
- Upar 3 number: **Aaj ki booking/order/appointment/admission** (label type se — TRD §10.1), **Pending approval**, **Garam lead**. Upar wala number aur neeche wali list **hamesha match** karenge (stat 8, list 4 + "+4 aur" — ye galti preview me pakdi gayi thi, dobara nahi).
- Neeche aaj ki list: time, customer naam, service/item/course, status — rows bhi type ke hisaab se (Kirana par order rows delivery time ke saath, salon wali booking rows nahi). Koi row aadhi kati nahi dikhegi.
- **Documents status strip:** "Documents: {ready} Ready · {processing} Processing" — tap par S-8 khule. Processing 10 minute se zyada atke to strip amber/laal warning dikhaye (failed ingestion chhupa nahi rahega).
- **2 shortcut cards:** "Price badlo" (→ S-10) aur "Document dalo" (→ S-8). Bottom nav me naye tab nahi — 5 tab pehle se full hain; ye dono kaam 2 tap me honge.
- Chhoti **cost strip**: "Aaj ka AI kharcha ₹{cost} · ₹{per_conversation}/conversation" (poora card S-7 me hai).
- Sync on ho to chhoti **sync line**: "Sheet: Synced · {time} pehle" (P1; off ho to line nahi).
- Data: `GET /admin/bookings`, `GET /admin/approvals`, `GET /admin/leads`.

**S-3 · Bookings / Orders / Appointments / Admissions (naam type se, TRD §10.1)**
- Date chuno → us din ki bookings/orders/appointments/admissions. Status badlo: confirm / cancel. Date label aur din chips me count wala shabd bhi type se badlega ("8 orders", "8 appointments").
- Har row par customer ka phone (tap par WhatsApp khule — baad me, P3 ke baad).
- Sync on ho to upar status: "Google Sheet: Synced · {time} pehle / Calendar: Synced" (P1, one-way Postgres → Sheet; sync fail ho to sach dikhao, purana "Synced" nahi).

**S-4 · Approvals (sabse zaroori screen)**
- Pending kaam ki list: kya kaam, kis customer ka, kitna paisa/risk.
- Do button: **Approve** / **Reject**. Dono par confirm poochho ("Pakka?").
- Approve hote hi customer ko confirmation message jayega (system bhejega, admin ko nahi bhejna padega).
- **Live counters niyam:** Approve/Reject hote hi bell badge, pending count aur S-2 ka pending number **usi pal ghatenge** — static counter mana hai (preview final me 2→1 verified hai).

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
- **Type ke hisaab se naam (poora dashboard, TRD §10.1 table):** Kirana par ye screen **Items & Price** (item, weight, price), S-3 **Orders**, slot ki jagah **delivery time**; Clinic par S-3 **Appointments**; Coaching par ye screen **Courses & Fees** aur S-3 **Admissions**. Sirf naam nahi — S-2/S-3/S-4/S-5/S-7 ke labels, demo rows, sync line, S-1 login ka business naam aur S-8 policy document ka naam bhi type se badlenge. Ye sab template config se badlega, alag screen nahi banegi. WhatsApp customer flows salon demo hi rahenge.
- Staff ki **shift assignment** yahi rahegi (kaun staff kis service ke liye available hai). Dukaan ke open/close hours yahan **nahi** honge — wo sirf S-11 Settings me hain. Slot dukaan hours ∩ staff shift se banta hai (niyam `trd.md` me hai, UI me do jagah nahi likha jayega).

**S-8 · Documents**
- Document upload par **kind choose** hoga: *Price list / Policy / FAQ / Menu* (chips) — `price_list` chune par hi price draft banege (`documents.kind`, api.md §5.8). Status dikhe: *Padh raha hai / Taiyaar hai / Fail*. **User ko "chunk", "RAG", "index" shabd kabhi nahi dikhenge** — Ready ka matlab user ki bhasha me: "AI ne padh liya hai".
- Document list: naam, kab upload hua, status. **Purana version list me "Band hai" state ke saath dikhega** ("AI isse jawab nahi deta") — sirf note me likhna kaafi nahi, band version aankh se dikhna chahiye.
- **Price list wale document par "Price draft dekho" action:** nayi price list Ready hote hi draft price table khule (S-0 Step 3 jaisa) — Admin Confirm kare to S-10 ke price update hon aur purani list band ho. **PDF se price auto-live kabhi nahi.**
- Document delete karne par uske chunk Qdrant se bhi hatenge — aadha delete mana hai. (Ye andar ki baat hai, user ko sirf "document hat gaya" dikhega.)

**S-9 · Evals (tumhare liye, admin ke liye nahi)**
- Aakhri eval run: total sawal, sahi, galat, handoff.
- Galat jawab wale sawal ki list — sudharne ke liye.

**S-11 · Settings (user: "setting mai kuch kamiya hai", 17 Dec 2026)**
- **Business Profile:** business naam, phone, address — edit ho sake. **Business Type selector:** Salon / Kirana / Clinic / Coaching chips; type badalne par template badlega aur nayi draft price table Confirm karni hogi (S-0 wala niyam — purani table tab tak chalegi).
- **Working Hours:** dukaan ke din-wise open/close time + band din toggle — **sirf yahi jagah hai** (staff shift S-10 me hai, dono alag cheezein hain).
- **Staff:** staff list (naam, role) + staff jodna.
- **WhatsApp Connection:** connected status, number, 24h window sthiti, template approval status.
- **AI Settings:** voice jawab on/off, photo samajhna on/off, auto reminder on/off, customer memory on/off, **discount approval limit** (₹500 se upar admin approval — `approvals` niyam yahi se badlega), AI bhasha (Hinglish/Hindi/English).
- **Notifications:** naya lead alert, handoff alert, roz subah report (9 AM) — on/off.
- **Sound & Animation (v2.5):** Sound on/off toggle (default ON), volume slider, Motion: Full/Kam toggle, aur "Sound suno" test buttons (Booking, Approval, Handoff, Success) — taaki Admin pehle sun kar faisla kare. Neeche saaf note: *"Sound sirf is dashboard me bajega. WhatsApp chat ke sound WhatsApp ke apne hote hain."* Sound band karne par bhi badge/toast/card har event par dikhega (Section 5.1 ka niyam).
- **Data & Safety:** customer data download, demo data reset, privacy note (phone mask).
- **Save bar:** badlav save karne par safalta sandesh; bina save kiye bahar jane par chetaavni.
- Entry: S-2 app bar ka gear icon + bottom nav "More" se.
- **More menu order (fix):** Services & Price → Documents → Report → Evals → Settings. Settings hamesha aakhri me (configuration sabse kam khulta hai; Services/Documents operational data hain, Settings ke andar nahi jayenge).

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

**Seema (pehle ye samjho):** Animation + Sound system **sirf Admin Dashboard** (S-0…S-11 + Test Chat) ke liye hai. WhatsApp customer chat ke sound aur animation **WhatsApp/Meta ke apne hote hain** — hum unhe nahi badal sakte, aur customer surface par koi sound/animation code nahi jayega. Preview ke WhatsApp mockups me jo bubble pop/typing dikhta hai, wo WhatsApp ke asal vyavhaar ki nakal hai, humara product code nahi.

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

---

## 6. AI Coding ke liye UI niyam

1. Screen sirf is file ki list se banege (S-0 se S-11). Nayi screen = pehle is file me entry.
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
