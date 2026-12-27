// Design tokens — web dashboard ke asal CSS se liye gaye hain
// (app/static/dashboard.css snapshot, 21 Dec ui-fix-pack se verify).
// Rang/font badalna ho to pehle web se milao, guess mat karo.
export const colors = {
  bg: '#F5FAFF', // --bg / --brand-soft
  surface: '#FFFFFF', // --surface, white app bar
  surface2: '#EFF6FF', // --surface-2
  surface3: '#E0F2FE', // --surface-3
  brand: '#1D7FE0', // --brand
  brandDeep: '#1668C4', // --brand-deep
  brandInk: '#14509E', // --brand-ink / --ink / --heading
  accent: '#38BDF8', // --accent / --azure
  accentDeep: '#0369A1', // --accent-deep
  accentSoft: '#E0F2FE', // --accent-soft
  ink2: '#334155', // --ink-2 / --text
  muted: '#5B7A99', // --muted
  faint: '#6D8CAB', // --faint
  line: '#DBEAFE', // --line / --border
  lineStrong: '#BFDBFE', // --line-strong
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
export const radius = { card: 14, chip: 999 } as const;
export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24 } as const;
