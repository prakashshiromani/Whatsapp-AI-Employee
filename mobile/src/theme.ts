// Design tokens — web dashboard ke asal CSS se liye gaye hain
// (app/static/dashboard.css snapshot, 21 Dec ui-fix-pack se verify).
// Rang/font badalna ho to pehle web se milao, guess mat karo.
//
// Senior UI/UX review (27 Dec, point 19): export naam/type wahi,
// sirf values contrast ke liye halki refine + naye token jode taaki
// screens me raw hex na likhna pade (UI/UX Pro Max: semantic token,
// body text contrast >= 4.5:1, 4/8 spacing rhythm, icon token).
//
// Audit3 hissa D contrast: faint #5F7E9D safed par ~4.3:1 tha
// (chhota text 4.5 se neeche) — #4E6E8C (~5.2:1). switchOff
// #C3D3E4 band switch ko lagbhag gayab kar deta tha — #9DB8D2.
// brand #1D7FE0 safed par ~3.9:1 hai: bade/icon/background ke
// liye theek, chhote text ke liye brandText (brandDeep) use karo.
export const colors = {
  bg: '#F5FAFF', // --bg / --brand-soft
  surface: '#FFFFFF', // --surface, white app bar
  surface2: '#EFF6FF', // --surface-2
  surface3: '#E0F2FE', // --surface-3
  brand: '#1D7FE0', // --brand
  brandDeep: '#1668C4', // --brand-deep
  brandText: '#1668C4', // chhota text: safed par 4.5:1 se upar
  brandInk: '#14509E', // --brand-ink / --ink / --heading
  accent: '#38BDF8', // --accent / --azure
  accentDeep: '#0369A1', // --accent-deep
  accentSoft: '#E0F2FE', // --accent-soft
  ink2: '#334155', // --ink-2 / --text
  // Web ka secondary text rang jo screens me 56 jagah raw hex tha —
  // ab token hai. Safed par contrast 5.75:1.
  ink3: '#45698C',
  // Pehle #5B7A99 tha (4.48:1, 4.5 se neeche) — wahi blue-grey
  // family, ek kadam gehra: 4.94:1.
  muted: '#52748F', // --muted (contrast refine)
  // Audit3 D: #5F7E9D (~4.3:1) se #4E6E8C (~5.2:1) — chhota
  // text bhi ab 4.5:1 paar karta hai.
  faint: '#4E6E8C', // --faint (contrast refine)
  line: '#DBEAFE', // --line / --border
  lineStrong: '#BFDBFE', // --line-strong
  // Status rang (Prakash locked: Confirmed blue, Completed green,
  // Cancelled red) — bg halka tint, fg gehra taaki chhota bold
  // badge text bhi 4.5:1 paar kare.
  okBg: '#E7F6EC',
  ok: '#166534',
  badBg: '#FDECEC',
  bad: '#B91C1C',
  badSolid: '#DC2626',
  warnBg: '#FEF3D8',
  warn: '#92400E',
  hotBg: '#FDEADD',
  hot: '#9A3412',
  infoBg: '#E0F2FE',
  info: '#1668C4', // = brandDeep, Confirmed blue
  switchOff: '#9DB8D2',
  scrim: 'rgba(15,42,80,0.45)',
} as const;

export const fonts = {
  heading: 'PlayfairDisplay_700Bold',
  headingSemi: 'PlayfairDisplay_600SemiBold',
  body: 'Inter_400Regular',
  bodyMedium: 'Inter_500Medium',
  bodySemi: 'Inter_600SemiBold',
  bodyBold: 'Inter_700Bold',
} as const;

// Web card radius 14px hai (.stat/.panel/.rows), wahi yahan.
// Baaki radius ek hi scale se: screens me 10/11/12/13/16/20 ka
// random mix tha — naye kaam me sirf ye token use karo
// (research: 3-4 radius values hi professional lagte hain).
export const radius = {
  sm: 10, // icon tile, chhota chip-box
  md: 12, // button, input, andar wala card
  card: 14, // web card
  lg: 16, // group card
  sheet: 20, // bottom sheet / bada dialog
  chip: 999,
} as const;

// 4/8 rhythm. xxl section ke beech ki saans ke liye.
export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;

// Type scale — screens ke asal size se banaya (11.5 badge se 26 h1).
// Naya text inhi me se chuno, beech ke random size mat banao.
export const type = {
  badge: 11.5,
  caption: 12.5,
  small: 13.5,
  body: 14.5,
  title: 15,
  cardTitle: 16,
  dialogTitle: 17,
  stat: 22,
  h1: 26,
} as const;

// Icon size token — ek hierarchy level par ek size
// (Pro Max pro-rules: consistent icon sizing/stroke).
export const icon = { sm: 16, md: 20, lg: 24, xl: 28 } as const;

// Touch target kam se kam 44 (iOS) / 48 (Android) — button/row
// ki minHeight isse neeche mat rakho.
export const touch = { min: 44, row: 56 } as const;

// Halki neeli shadow — safed card ko #F5FAFF bg se uthane ke liye.
// Border ke saath dono rakho: shadow depth, border kinara.
export const shadow = {
  card: {
    shadowColor: '#14509E',
    shadowOpacity: 0.07,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 3 },
    elevation: 2,
  },
  raised: {
    shadowColor: '#0F2A50',
    shadowOpacity: 0.16,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 10 },
    elevation: 8,
  },
} as const;
