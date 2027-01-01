// i18n bache shabd — Audit3 hissa D.
//
// Naye kaam (forgot password, offline queue, unsaved warning,
// do-device chetaavni, push setup) ke shabd teen bhasha me yahan
// hain. i18n.tsx (557 key wali badi file) se takrao na ho isliye
// alag file hai; merge par in key ko STRINGS me ghusa dena sirf
// safai hai, tab tak screen tExtra(lang, key) use kare.
import type { Lang } from './i18n';

export const EXTRA_STRINGS: Record<string, Record<Lang, string>> = {
  'auth.forgot': {
    hinglish: 'Password bhool gaye?',
    english: 'Forgot password?',
    hindi: 'पासवर्ड भूल गए?',
  },
  'auth.forgot_sub': {
    hinglish: 'Reset link email par jayega',
    english: 'We will email you a reset link',
    hindi: 'रीसेट लिंक ईमेल पर जाएगा',
  },
  'auth.forgot_title': { hinglish: 'Password bhool gaye', english: 'Forgot password', hindi: 'पासवर्ड भूल गए' },
  'auth.forgot_id': { hinglish: 'Username ya email', english: 'Username or email', hindi: 'यूज़रनेम या ईमेल' },
  'auth.forgot_ph': { hinglish: 'Username ya email likho', english: 'Type your username or email', hindi: 'यूज़रनेम या ईमेल लिखें' },
  'auth.forgot_send': { hinglish: 'Reset link bhejo', english: 'Send reset link', hindi: 'रीसेट लिंक भेजें' },
  'auth.back_login': { hinglish: 'Login par wapas', english: 'Back to login', hindi: 'लॉगिन पर वापस' },
  'auth.forgot_sent': {
    hinglish: 'Agar account par email set hai to reset link bhej diya gaya hai',
    english: 'If an email is set on the account, a reset link has been sent',
    hindi: 'यदि खाते पर ईमेल सेट है तो रीसेट लिंक भेज दिया गया है',
  },
  'auth.reset_done': {
    hinglish: 'Password badal gaya, naye password se login karo',
    english: 'Password changed, log in with the new password',
    hindi: 'पासवर्ड बदल गया, नए पासवर्ड से लॉगिन करें',
  },
  'offline.queued': {
    hinglish: 'Net band hai — kaam save ho gaya, net aate hi bhej denge',
    english: 'No internet — saved, will send when internet returns',
    hindi: 'इंटरनेट बंद है — काम सेव हो गया, इंटरनेट आते ही भेज देंगे',
  },
  'offline.sent': {
    hinglish: 'Ruka hua kaam bhej diya gaya',
    english: 'Pending work has been sent',
    hindi: 'रुका हुआ काम भेज दिया गया',
  },
  'unsaved.title': {
    hinglish: 'Bina save kiye jao?',
    english: 'Leave without saving?',
    hindi: 'बिना सेव किए जाएँ?',
  },
  'unsaved.body': {
    hinglish: 'Jo likha hai wo save nahi hua hai',
    english: 'What you typed has not been saved',
    hindi: 'जो लिखा है वह सेव नहीं हुआ है',
  },
  'unsaved.stay': { hinglish: 'Ruko', english: 'Stay', hindi: 'रुकें' },
  'unsaved.leave': { hinglish: 'Chhod do', english: 'Discard', hindi: 'छोड़ दें' },
  'session.conflict': {
    hinglish: 'Ye account ek se zyada phone par login hai',
    english: 'This account is logged in on more than one phone',
    hindi: 'यह खाता एक से ज़्यादा फ़ोन पर लॉगिन है',
  },
  'push.not_configured': {
    hinglish: 'Push setup abhi baki hai, band app par notification nahi aayegi',
    english: 'Push setup is pending, notifications will not arrive when the app is closed',
    hindi: 'पुश सेटअप बाकी है, बंद ऐप पर सूचना नहीं आएगी',
  },
  'app.load_more': {
    hinglish: 'Aur dikhao',
    english: 'Show more',
    hindi: 'और दिखाएँ',
  },
};

export function tExtra(lang: Lang, key: string): string {
  return EXTRA_STRINGS[key]?.[lang] ?? EXTRA_STRINGS[key]?.english ?? key;
}
