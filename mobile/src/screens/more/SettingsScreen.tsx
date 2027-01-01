// Settings — web settings.html hu-bahu section/order/shabd, light-blue.
// Har save asal mobile API par jata hai; success tick/toast sirf asal
// safalta par. 27 Dec 2026 fix pack (Prakash points 5-14, 18):
// chips/toggles tap = auto-save (Save changes gaya), WhatsApp card
// web jaisa Change number/Remove ke saath, date/time ke liye
// calendar (Sunday red) + clock picker, sound preview hamesha baje,
// holiday list upar, staff Activate, har confirm beech wala
// ConfirmPopup (bottom sheet band). Password kabhi log/cache/
// storage me nahi jata, sirf usi ek API call me rehta hai.
import { Ionicons } from '@expo/vector-icons';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as ImagePicker from 'expo-image-picker';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  ActivityIndicator,
  Image,
  KeyboardAvoidingView,
  Linking,
  Modal,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';

import {
  api,
  apiRequest,
  apiUpload,
  appendFilePart,
  fetchSessions,
  setRecoveryEmail,
} from '../../api/client';
import { pushConfigMessage } from '../../push';
import { useSession } from '../../auth/session';
import { AudienceChips } from '../../components/AudienceChips';
import { BusinessLogo } from '../../components/BusinessLogo';
import { useActionError } from '../../components/ActionUi';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import {
  DateTimeField,
  formatTimeHHMM,
  parseISODate,
  parseTimeHHMM,
  toISODate,
} from '../../components/DateTimeField';
import { Badge, ErrorCard, FxSlide, Ini, LoadingCard, NoteLine, PageTitle } from '../../components/DataUi';
import { FxButton, type FxButtonVariant, type FxButtonState } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { friendlyError, LANGS, translateIn, useI18n, type Lang } from '../../i18n';
import { isSoundOn, playSound, previewSound, setSoundOn, setSoundVolume, type SoundName } from '../../sound';
import { colors, fonts, radius } from '../../theme';

// Web app/i18n.py ke settings shabd hu-bahu (mobile i18n me abhi ye
// keys nahi hain, isliye screen ke andar rakhe hain).
const STRINGS: Record<string, Record<Lang, string>> = {
 "settings.sub_preview": {
  "hinglish": "{type}, staff aur AI — sab control yahin se",
  "english": "{type}, staff and AI — all controls live here",
  "hindi": "{type}, staff और AI — सब कंट्रोल यहीं से"
 },
 "settings.staff_note": {
  "hinglish": "Tum staff login se aaye ho — settings dekh sakte ho, badlav sirf owner kar sakta hai.",
  "english": "You're signed in with a staff login — you can view settings, only the owner can change them.",
  "hindi": "आप स्टाफ़ लॉगिन से आए हैं — सेटिंग्स देख सकते हैं, बदलाव सिर्फ़ मालिक कर सकता है।"
 },
 "settings.business_profile": {
  "hinglish": "Business Profile",
  "english": "Business Profile",
  "hindi": "व्यवसाय प्रोफ़ाइल"
 },
 "settings.wa_connection": {
  "hinglish": "WhatsApp Connection",
  "english": "WhatsApp Connection",
  "hindi": "WhatsApp कनेक्शन"
 },
 "settings.google_section": {
  "hinglish": "Google Sheet + Calendar",
  "english": "Google Sheet + Calendar",
  "hindi": "Google Sheet + Calendar"
 },
 "settings.google_sub": {
  "hinglish": "Booking apne aap Sheet aur Calendar me jayegi — sirf Gmail chunke Allow dabana hai",
  "english": "Bookings go to your Sheet and Calendar automatically — just pick your Gmail and tap Allow",
  "hindi": "बुकिंग अपने आप Sheet और Calendar में जाएगी — सिर्फ़ Gmail चुनकर Allow दबाना है"
 },
 "settings.google_sheet": {
  "hinglish": "Google Sheet",
  "english": "Google Sheet",
  "hindi": "Google Sheet"
 },
 "settings.google_calendar": {
  "hinglish": "Calendar",
  "english": "Calendar",
  "hindi": "Calendar"
 },
 "settings.google_connect_sheet": {
  "hinglish": "Connect Google Sheet",
  "english": "Connect Google Sheet",
  "hindi": "Connect Google Sheet"
 },
 "settings.google_connect_calendar": {
  "hinglish": "Connect Calendar",
  "english": "Connect Calendar",
  "hindi": "Connect Calendar"
 },
 "settings.google_connected": {
  "hinglish": "Connected",
  "english": "Connected",
  "hindi": "जुड़ा हुआ"
 },
 "settings.google_not_connected": {
  "hinglish": "Nahi juda",
  "english": "Not connected",
  "hindi": "जुड़ा नहीं"
 },
 "settings.google_disconnect": {
  "hinglish": "Disconnect",
  "english": "Disconnect",
  "hindi": "Disconnect"
 },
 "settings.google_connect": {
  "hinglish": "Connect",
  "english": "Connect",
  "hindi": "जोड़ें"
 },
 "settings.google_reconnect_btn": {
  "hinglish": "Reconnect",
  "english": "Reconnect",
  "hindi": "फिर जोड़ें"
 },
 "settings.google_reconnect_status": {
  "hinglish": "Dobara connect karo",
  "english": "Reconnect needed",
  "hindi": "फिर जोड़ना होगा"
 },
 "settings.google_setup_pending": {
  "hinglish": "Google connect ka setup abhi baki hai — ye chalu hote hi yahin button kaam karega.",
  "english": "Google connect setup is still pending — this button will work as soon as it is ready.",
  "hindi": "Google connect का setup अभी बाकी है — यह चालू होते ही यहीं button काम करेगा।"
 },
 "settings.google_reconnect": {
  "hinglish": "Google connection khatam ho gaya hai — dobara connect karo, booking tab tak surakshit hai.",
  "english": "Google connection has ended — connect again, your bookings are safe meanwhile.",
  "hindi": "Google connection ख़त्म हो गया है — दोबारा connect करो, बुकिंग तब तक सुरक्षित है।"
 },
 "settings.google_failed": {
  "hinglish": "{n} booking Google me nahi ja payi — peeche dobara try ho raha hai.",
  "english": "{n} bookings could not reach Google — retrying in the background.",
  "hindi": "{n} बुकिंग Google में नहीं जा पाई — पीछे दोबारा try हो रहा है।"
 },
 "settings.google_pending": {
  "hinglish": "{n} booking ka Google sync baki hai — peeche dobara try ho raha hai.",
  "english": "{n} bookings are still syncing to Google — retrying in the background.",
  "hindi": "{n} बुकिंग का Google sync बाकी है — पीछे दोबारा try हो रहा है।"
 },
 "settings.working_hours": {
  "hinglish": "Working Hours",
  "english": "Working hours",
  "hindi": "काम के घंटे"
 },
 "settings.ai_section": {
  "hinglish": "AI employee",
  "english": "AI employee",
  "hindi": "AI कर्मचारी"
 },
 "settings.staff_title": {
  "hinglish": "Staff",
  "english": "Staff",
  "hindi": "स्टाफ़"
 },
 "settings.customer_sees_name": {
  "hinglish": "Customer ko yahi naam dikhta hai",
  "english": "Customers see this name",
  "hindi": "ग्राहक को यही नाम दिखता है"
 },
 "settings.logo_label": {
  "hinglish": "Business logo (photo)",
  "english": "Business logo (photo)",
  "hindi": "बिज़नेस लोगो (फ़ोटो)"
 },
 "settings.logo_hint": {
  "hinglish": "PNG, JPG ya WebP, 1 MB tak. Logo na ho to naam ke pehle akshar dikhenge.",
  "english": "PNG, JPG or WebP, up to 1 MB. Without a logo, your name initials are shown.",
  "hindi": "PNG, JPG या WebP, 1 MB तक। लोगो न हो तो नाम के पहले अक्षर दिखेंगे।"
 },

 "settings.logo_add": {
  "hinglish": "Logo lagao",
  "english": "Add logo",
  "hindi": "लोगो लगाओ"
 },
 "settings.logo_change": {
  "hinglish": "Logo badlo",
  "english": "Change logo",
  "hindi": "लोगो बदलो"
 },
 "settings.logo_remove": {
  "hinglish": "Logo hatao",
  "english": "Remove logo",
  "hindi": "लोगो हटाओ"
 },
 "settings.logo_remove_confirm": {
  "hinglish": "Logo hata dein? Phir naam ke pehle akshar dikhenge.",
  "english": "Remove the logo? Your name initials will be shown instead.",
  "hindi": "लोगो हटा दें? फिर नाम के पहले अक्षर दिखेंगे।"
 },
 "settings.logo_preview_title": {
  "hinglish": "Logo aisa dikhega",
  "english": "This is how your logo will look",
  "hindi": "लोगो ऐसा दिखेगा"
 },
 "settings.logo_preview_sub": {
  "hinglish": "Upar wale hisse me naam ke saath yahi logo dikhega. Pasand ho to lagao, warna doosri photo chuno.",
  "english": "This logo will appear next to your name at the top. Use it, or choose another photo.",
  "hindi": "ऊपर वाले हिस्से में नाम के साथ यही लोगो दिखेगा। पसंद हो तो लगाओ, वरना दूसरी फ़ोटो चुनो।"
 },
 "settings.logo_use": {
  "hinglish": "Ye logo lagao",
  "english": "Use this logo",
  "hindi": "यह लोगो लगाओ"
 },
 "settings.logo_choose_another": {
  "hinglish": "Doosri photo",
  "english": "Choose another",
  "hindi": "दूसरी फ़ोटो"
 },
 "settings.logo_cancel": {
  "hinglish": "Cancel",
  "english": "Cancel",
  "hindi": "Cancel"
 },
 "settings.logo_permission": {
  "hinglish": "Photo chunne ke liye gallery ki permission chahiye. Phone ki Settings me jaakar app ko photo ki permission do.",
  "english": "Gallery permission is needed to choose a photo. Allow photo access for this app in your phone Settings.",
  "hindi": "फ़ोटो चुनने के लिए gallery की permission चाहिए। फ़ोन की Settings में जाकर app को फ़ोटो की permission दो।"
 },
 "settings.logo_too_big": {
  "hinglish": "Ye image {size} hai — logo 1 MB se bada nahi ho sakta. Chhoti image chuno.",
  "english": "This image is {size} — a logo cannot be over 1 MB. Choose a smaller image.",
  "hindi": "यह image {size} है — लोगो 1 MB से बड़ा नहीं हो सकता। छोटी image चुनो।"
 },
 "settings.logo_bad_type": {
  "hinglish": "Sirf PNG, JPG ya WebP image chalegi.",
  "english": "Only PNG, JPG or WebP images work.",
  "hindi": "सिर्फ़ PNG, JPG या WebP image चलेगी।"
 },
 "settings.logo_saved": {
  "hinglish": "Logo lag gaya",
  "english": "Logo saved",
  "hindi": "लोगो लग गया"
 },
 "settings.logo_removed": {
  "hinglish": "Logo hata diya",
  "english": "Logo removed",
  "hindi": "लोगो हटा दिया"
 },
 "settings.logo_crop_hint": {
  "hinglish": "Photo chunte hi crop screen khulegi — logo ko gol ghare me set karke aage badho.",
  "english": "Choosing a photo opens the crop screen — fit your logo in the circle and continue.",
  "hindi": "फ़ोटो चुनते ही crop screen खुलेगी — लोगो को गोल घेरे में set करके आगे बढ़ो।"
 },
 "settings.business_type": {
  "hinglish": "Business type",
  "english": "Business type",
  "hindi": "व्यवसाय का प्रकार"
 },
 "settings.business_type_sub": {
  "hinglish": "Template isi se banta hai — service/item, slot/delivery, booking/order",
  "english": "The template comes from this — service/item, slot/delivery, booking/order",
  "hindi": "टेम्पलेट इसी से बनता है — service/item, slot/delivery, booking/order"
 },
 "settings.audience": {
  "hinglish": "Shop kis ke liye hai",
  "english": "Who is this shop for",
  "hindi": "Shop किसके लिए है"
 },
 "settings.audience_sub": {
  "hinglish": "Bot ladies/gents wale sawal ka jawab isi se dega. Na chuno to aisa sawal team ko jayega, bot andaza nahi lagayega.",
  "english": "The bot answers ladies/gents questions from this. If unset, such questions go to the team; the bot will not guess.",
  "hindi": "Bot ladies/gents वाले सवाल का जवाब इसी से देगा। न चुनो तो ऐसा सवाल team को जाएगा, bot अंदाज़ा नहीं लगाएगा।"
 },
 "settings.audience_mens": {
  "hinglish": "Sirf gents",
  "english": "Men only",
  "hindi": "सिर्फ gents"
 },
 "settings.audience_womens": {
  "hinglish": "Sirf ladies",
  "english": "Women only",
  "hindi": "सिर्फ ladies"
 },
 "settings.audience_both": {
  "hinglish": "Dono",
  "english": "Both",
  "hindi": "दोनों"
 },
 "settings.audience_unset": {
  "hinglish": "Abhi nahi batana",
  "english": "Not set yet",
  "hindi": "अभी नहीं बताना"
 },
 "settings.wa_connected_title": {
  "hinglish": "Connected",
  "english": "Connected",
  "hindi": "जुड़ा हुआ"
 },
 "settings.wa_partial_title": {
  "hinglish": "WhatsApp number",
  "english": "WhatsApp number",
  "hindi": "WhatsApp नंबर"
 },
 "settings.wa_not_connected": {
  "hinglish": "Abhi connected nahi hai",
  "english": "Not connected yet",
  "hindi": "अभी जुड़ा नहीं है"
 },
 "settings.wa_window_line": {
  "hinglish": "{number} · 24h window: {state}",
  "english": "{number} · 24h window: {state}",
  "hindi": "{number} · 24h window: {state}"
 },
 "settings.wa_number_id": {
  "hinglish": "Number ID {masked}",
  "english": "Number ID {masked}",
  "hindi": "Number ID {masked}"
 },
 "settings.wa_open": {
  "hinglish": "khula hai",
  "english": "open",
  "hindi": "खुला है"
 },
 "settings.wa_closed": {
  "hinglish": "band hai",
  "english": "closed",
  "hindi": "बंद है"
 },
 "settings.wa_last_msg_line": {
  "hinglish": "Aakhri customer message: {when}",
  "english": "Last customer message: {when}",
  "hindi": "आखिरी ग्राहक संदेश: {when}"
 },
 "settings.wa_window_until": {
  "hinglish": "window {when} tak khula hai",
  "english": "window open until {when}",
  "hindi": "विंडो {when} तक खुली है"
 },
 "settings.wa_template_needed": {
  "hinglish": "ab message ke liye approved template chahiye hoga",
  "english": "an approved template is needed to message now",
  "hindi": "अब संदेश के लिए approved template चाहिए होगा"
 },
 "settings.wa_partial_sub": {
  "hinglish": "Number ID ka saboot ya pehla customer message baki hai — dono milte hi Connected dikhega.",
  "english": "Proof of the Number ID or the first customer message is still missing — Connected will show once both are there.",
  "hindi": "Number ID का सबूत या पहला ग्राहक संदेश बाकी है — दोनों मिलते ही Connected दिखेगा।"
 },
 "settings.wa_live": {
  "hinglish": "Live",
  "english": "Live",
  "hindi": "Live"
 },
 "settings.wa_partial": {
  "hinglish": "Setup aadha hai",
  "english": "Setup incomplete",
  "hindi": "सेटअप अधूरा है"
 },
 "settings.wa_not_connected_badge": {
  "hinglish": "Nahi juda",
  "english": "Not connected",
  "hindi": "जुड़ा नहीं"
 },
 "settings.failed_msgs": {
  "hinglish": "Fail hue message",
  "english": "Failed messages",
  "hindi": "फ़ेल हुए संदेश"
 },
 "settings.failed_some": {
  "hinglish": "{n} message fail hue hain — Chat screen par dobara bhejne ka button hai",
  "english": "{n} messages failed — there is a resend button on the Chat screen",
  "hindi": "{n} संदेश फ़ेल हुए हैं — Chat स्क्रीन पर दोबारा भेजने का बटन है"
 },
 "settings.failed_none": {
  "hinglish": "Koi message fail nahi hua",
  "english": "No message has failed",
  "hindi": "कोई संदेश फ़ेल नहीं हुआ"
 },
 "settings.wa_connect_guide": {
  "hinglish": "Meta app dashboard me Use cases → Connect on WhatsApp → Customize → Basic setup kholo, wahan se Phone Number ID copy karke yahan daalo. Connect dabane par ek 6-ank ka proof code dikhega — apne business WhatsApp number se hamare diye hue number par wo code bhejo, tabhi connection live hoga. Code 30 minute chalega. Token server par rehta hai, yahan sirf Number ID chahiye.",
  "english": "In the Meta app dashboard open Use cases → Connect on WhatsApp → Customize → Basic setup, copy the Phone Number ID and paste it here. You will then see a 6-digit proof code — send that code from your business WhatsApp number to the number we show you, and only then the connection goes live. The code works for 30 minutes. The token stays on the server; only the Number ID is needed here.",
  "hindi": "Meta app dashboard में Use cases → Connect on WhatsApp → Customize → Basic setup खोलें, वहाँ से Phone Number ID कॉपी करके यहाँ डालें। Connect दबाने पर एक 6-अंक का proof code दिखेगा — अपने business WhatsApp number से हमारे दिए हुए number पर वह code भेजें, तभी connection live होगा। Code 30 minute चलेगा। टोकन सर्वर पर रहता है, यहाँ सिर्फ़ Number ID चाहिए।"
 },
 "settings.working_hours_sub": {
  "hinglish": "{type} ke open/close hours + band din",
  "english": "{type} open/close hours + closed days",
  "hindi": "{type} के खुलने/बंद होने के घंटे + बंद दिन"
 },
 "settings.open_day": {
  "hinglish": "Khula",
  "english": "Open",
  "hindi": "खुला"
 },
 "settings.closed_day": {
  "hinglish": "Band din",
  "english": "Closed",
  "hindi": "बंद दिन"
 },
 "settings.half_day": {
  "hinglish": "Aadha din",
  "english": "Half day",
  "hindi": "आधा दिन"
 },
 "settings.ai_section_sub": {
  "hinglish": "Bot ko kabhi bhi pause karo",
  "english": "Pause the bot anytime",
  "hindi": "बॉट को कभी भी रोकें"
 },
 "settings.ai_on": {
  "hinglish": "AI chalu hai",
  "english": "AI is on",
  "hindi": "AI चालू है"
 },
 "settings.ai_on_sub": {
  "hinglish": "Band ho to message Handoff queue me aayenge",
  "english": "Off: messages go to the Handoff queue",
  "hindi": "बंद हो तो संदेश हैंडऑफ कतार में आएँगे"
 },
 "settings.reminder_title": {
  "hinglish": "Auto reminder",
  "english": "Auto reminder",
  "hindi": "ऑटो रिमाइंडर"
 },
 "settings.reminder_sub": {
  "hinglish": "{action} se pehle WhatsApp reminder",
  "english": "WhatsApp reminder before the {action}",
  "hindi": "{action} से पहले WhatsApp रिमाइंडर"
 },
 "settings.memory_title": {
  "hinglish": "Customer memory",
  "english": "Customer memory",
  "hindi": "ग्राहक मेमोरी"
 },
 "settings.memory_sub": {
  "hinglish": "Staff, service aur samay yaad rakhe",
  "english": "Remembers staff, service & time",
  "hindi": "स्टाफ़, सेवा और समय याद रखे"
 },
 "settings.coming_soon": {
  "hinglish": "Jald aa raha hai",
  "english": "Coming soon",
  "hindi": "जल्द आ रहा है"
 },
 "settings.coming_soon_sub": {
  "hinglish": "Ye features abhi band hain — chalu hote hi yahin switch milega.",
  "english": "These features are off for now — the switch will appear here when they go live.",
  "hindi": "ये फ़ीचर अभी बंद हैं — चालू होते ही यहाँ स्विच मिलेगा।"
 },
 "settings.voice_title": {
  "hinglish": "Voice jawab",
  "english": "Voice replies",
  "hindi": "आवाज़ जवाब"
 },
 "settings.voice_sub": {
  "hinglish": "Voice jawab — abhi chalu nahi",
  "english": "Voice replies — not live yet",
  "hindi": "आवाज़ जवाब — अभी चालू नहीं"
 },
 "settings.photo_title": {
  "hinglish": "Photo message",
  "english": "Photo messages",
  "hindi": "फ़ोटो मैसेज"
 },
 "settings.photo_sub": {
  "hinglish": "Photo padhna — abhi chalu nahi",
  "english": "Photo reading — not live yet",
  "hindi": "फ़ोटो पढ़ना — अभी चालू नहीं"
 },
 "settings.discount_limit": {
  "hinglish": "Bot ki discount hadd",
  "english": "Bot's own discount limit",
  "hindi": "बॉट की छूट की सीमा"
 },
 "settings.discount_limit_sub": {
  "hinglish": "Zyada ke liye Admin approval",
  "english": "More needs Admin approval",
  "hindi": "ज़्यादा के लिए एडमिन मंज़ूरी"
 },
 "settings.reply_language_note": {
  "hinglish": "Customer ki bhasha me jawab de",
  "english": "Replies in the customer's language",
  "hindi": "ग्राहक की भाषा में जवाब दे"
 },
 "settings.booking_section": {
  "hinglish": "Booking settings",
  "english": "Booking settings",
  "hindi": "बुकिंग सेटिंग्स"
 },
 "settings.booking_section_sub": {
  "hinglish": "Slot inhi niyamon se bante hain",
  "english": "Slots are made by these rules",
  "hindi": "स्लॉट इन्हीं नियमों से बनते हैं"
 },
 "settings.min_lead": {
  "hinglish": "Booking kitni der pehle",
  "english": "Minimum booking lead time",
  "hindi": "बुकिंग कितनी देर पहले"
 },
 "settings.min_lead_sub": {
  "hinglish": "Customer isse kam samay pehle ki booking nahi kar sakta (minute)",
  "english": "Customers can't book closer than this (minutes)",
  "hindi": "ग्राहक इससे कम समय पहले की बुकिंग नहीं कर सकता (मिनट)"
 },
 "settings.buffer": {
  "hinglish": "Do booking ke beech ka samay",
  "english": "Gap between bookings",
  "hindi": "दो बुकिंग के बीच का समय"
 },
 "settings.buffer_sub": {
  "hinglish": "Ek booking ke baad itna khali samay rahega (minute)",
  "english": "This much free time stays after each booking (minutes)",
  "hindi": "एक बुकिंग के बाद इतना खाली समय रहेगा (मिनट)"
 },
 "settings.approval_alert": {
  "hinglish": "Approval alert",
  "english": "Approval alert",
  "hindi": "मंज़ूरी की सूचना"
 },
 "settings.approval_alert_sub": {
  "hinglish": "Bada discount approval maange to dashboard par sound + toast se batao",
  "english": "Alert on the dashboard with sound + toast when a big discount needs approval",
  "hindi": "बड़ी छूट मंज़ूरी मांगे तो डैशबोर्ड पर आवाज़ + सूचना से बताएँ"
 },
 "settings.lead_alert": {
  "hinglish": "Naya lead alert",
  "english": "New lead alert",
  "hindi": "नई लीड की सूचना"
 },
 "settings.lead_alert_sub": {
  "hinglish": "Garam lead aaye to dashboard par batao",
  "english": "Alert on the dashboard when a hot lead arrives",
  "hindi": "गरम लीड आए तो डैशबोर्ड पर बताएँ"
 },
 "settings.handoff_alert": {
  "hinglish": "Handoff alert",
  "english": "Handoff alert",
  "hindi": "हैंडऑफ की सूचना"
 },
 "settings.handoff_alert_sub": {
  "hinglish": "Customer insaan maange to dashboard par batao",
  "english": "Alert on the dashboard when a customer asks for a human",
  "hindi": "ग्राहक इंसान मांगे तो डैशबोर्ड पर बताएँ"
 },
 "settings.morning_report": {
  "hinglish": "Roz subah report",
  "english": "Daily morning report",
  "hindi": "रोज़ सुबह रिपोर्ट"
 },
 "settings.sound_motion": {
  "hinglish": "Sound aur motion",
  "english": "Sound and motion",
  "hindi": "आवाज़ और मोशन"
 },
 "settings.admin_only": {
  "hinglish": "Sirf Admin ke liye",
  "english": "For Admin only",
  "hindi": "सिर्फ़ एडमिन के लिए"
 },
 "settings.sound": {
  "hinglish": "Sound",
  "english": "Sound",
  "hindi": "आवाज़"
 },
 "settings.sound_sub": {
  "hinglish": "Dashboard ke important event par sound baje (default chalu hai)",
  "english": "A sound plays on important dashboard events (on by default)",
  "hindi": "डैशबोर्ड के ज़रूरी इवेंट पर आवाज़ बजेगी (डिफ़ॉल्ट चालू है)"
 },
 "settings.volume": {
  "hinglish": "Volume",
  "english": "Volume",
  "hindi": "आवाज़ की तेज़ी"
 },
 "settings.volume_sub": {
  "hinglish": "Sound kitna tez ho",
  "english": "How loud the sound is",
  "hindi": "आवाज़ कितनी तेज़ हो"
 },
 "settings.sound_test": {
  "hinglish": "Sound suno",
  "english": "Hear the sound",
  "hindi": "आवाज़ सुनें"
 },
 "settings.sound_test_sub": {
  "hinglish": "Kisi bhi button ko dabao — wahi sound bajega jo asal event par bajta hai",
  "english": "Tap any button — the same sound plays as on the real event",
  "hindi": "किसी भी बटन को दबाएँ — वही आवाज़ बजेगी जो असली इवेंट पर बजती है"
 },
 "settings.snd_booking": {
  "hinglish": "Nayi Booking",
  "english": "New booking",
  "hindi": "नई बुकिंग"
 },
 "settings.snd_message": {
  "hinglish": "Naya Message",
  "english": "New message",
  "hindi": "नया संदेश"
 },
 "settings.snd_success": {
  "hinglish": "Success",
  "english": "Success",
  "hindi": "सफलता"
 },
 "settings.snd_approval": {
  "hinglish": "Approval Alert",
  "english": "Approval alert",
  "hindi": "मंज़ूरी अलर्ट"
 },
 "settings.snd_handoff": {
  "hinglish": "Handoff Alert",
  "english": "Handoff alert",
  "hindi": "हैंडऑफ अलर्ट"
 },
 "settings.snd_error": {
  "hinglish": "Error",
  "english": "Error",
  "hindi": "एरर"
 },
 "settings.snd_order": {
  "hinglish": "Order / Payment",
  "english": "Order / Payment",
  "hindi": "ऑर्डर / पेमेंट"
 },
 "settings.snd_report": {
  "hinglish": "Subah Report",
  "english": "Morning report",
  "hindi": "सुबह रिपोर्ट"
 },
 "settings.motion": {
  "hinglish": "Motion",
  "english": "Motion",
  "hindi": "मोशन"
 },
 "settings.motion_sub": {
  "hinglish": "Screen badalne ki animation",
  "english": "Screen-change animation",
  "hindi": "स्क्रीन बदलने की एनिमेशन"
 },
 "settings.motion_full": {
  "hinglish": "Full",
  "english": "Full",
  "hindi": "फुल"
 },
 "settings.motion_less": {
  "hinglish": "Kam",
  "english": "Less",
  "hindi": "कम"
 },
 "settings.save_changes": {
  "hinglish": "Badlav save karo",
  "english": "Save changes",
  "hindi": "बदलाव सेव करें"
 },
 "settings.ui_language_sub": {
  "hinglish": "Dashboard ki screen ki bhasha",
  "english": "The dashboard screen's language",
  "hindi": "डैशबोर्ड की स्क्रीन की भाषा"
 },
 "settings.ui_language_save": {
  "hinglish": "Bhasha save karo",
  "english": "Save language",
  "hindi": "भाषा सेव करें"
 },
 "settings.special_holiday": {
  "hinglish": "Khaas chhutti (tarikh)",
  "english": "Special holiday (date)",
  "hindi": "ख़ास छुट्टी (तारीख़)"
 },
 "settings.weekly_closed_hint": {
  "hinglish": "Hafte ka band din Working Hours se set hota hai",
  "english": "The weekly closed day is set in Working Hours",
  "hindi": "हफ़्ते का बंद दिन काम के घंटों से तय होता है"
 },
 "settings.special_holiday_row": {
  "hinglish": "Khaas chhutti — is din booking nahi hogi",
  "english": "Special holiday — no bookings on this day",
  "hindi": "ख़ास छुट्टी — इस दिन बुकिंग नहीं होगी"
 },
 "settings.remove": {
  "hinglish": "Hatao",
  "english": "Remove",
  "hindi": "हटाएँ"
 },
 "settings.no_special_holiday": {
  "hinglish": "Koi khaas chhutti nahi hai",
  "english": "No special holidays",
  "hindi": "कोई ख़ास छुट्टी नहीं है"
 },
 "settings.weekly_closed_prefix": {
  "hinglish": "Hafte ka band din:",
  "english": "Weekly closed day:",
  "hindi": "हफ़्ते का बंद दिन:"
 },
 "settings.add_special_holiday": {
  "hinglish": "Khaas chhutti jodo",
  "english": "Add a special holiday",
  "hindi": "ख़ास छुट्टी जोड़ें"
 },
 "settings.special_holiday_date": {
  "hinglish": "Khaas chhutti ki date",
  "english": "Special holiday date",
  "hindi": "ख़ास छुट्टी की तारीख़"
 },
 "settings.special_holiday_owner_only": {
  "hinglish": "Khaas chhutti badalna sirf owner kar sakta hai.",
  "english": "Only the owner can change special holidays.",
  "hindi": "ख़ास छुट्टी बदलना सिर्फ़ मालिक कर सकता है।"
 },
 "settings.staff_section": {
  "hinglish": "Staff",
  "english": "Staff",
  "hindi": "स्टाफ़"
 },
 "settings.people_suffix": {
  "hinglish": "log",
  "english": "people",
  "hindi": "लोग"
 },
 "settings.all_staff_hint": {
  "hinglish": "Jis service par kisi ka tick nahi hai, wo service sab staff kar sakte hain: {names}. Kisi ek ko rokna ho to baaki staff par tick karo.",
  "english": "A service with no ticks can be done by all staff: {names}. To limit it, tick the other staff.",
  "hindi": "जिस सेवा पर किसी का टिक नहीं है, वो सेवा सब स्टाफ़ कर सकते हैं: {names}। किसी एक को रोकना हो तो बाकी स्टाफ़ पर टिक करें।"
 },
 "settings.break_word": {
  "hinglish": "Break",
  "english": "Break",
  "hindi": "ब्रेक"
 },
 "settings.staff_services_title": {
  "hinglish": "{name} kya-kya karta hai",
  "english": "Services {name} does",
  "hindi": "{name} क्या-क्या करता है"
 },
 "settings.staff_services_hint": {
  "hinglish": "Tick karo — koi tick nahi matlab sab services",
  "english": "Tick the services — no tick means all services",
  "hindi": "टिक करें — कोई टिक नहीं मतलब सारी सेवाएँ"
 },
 "settings.staff_services_save": {
  "hinglish": "Services save karo",
  "english": "Save services",
  "hindi": "सेवाएँ सेव करें"
 },
 "settings.staff_services_count": {
  "hinglish": "{selected} of {total}",
  "english": "{selected} of {total}",
  "hindi": "{total} में से {selected}"
 },
 "settings.staff_services_tap": {
  "hinglish": "Badalne ke liye tap karo",
  "english": "Tap to change services",
  "hindi": "बदलने के लिए टैप करें"
 },
 "settings.staff_services_all": {
  "hinglish": "Sab services",
  "english": "All services",
  "hindi": "सारी सेवाएँ"
 },
 "settings.staff_services_more": {
  "hinglish": "+{count} aur",
  "english": "+{count} more",
  "hindi": "+{count} और"
 },
 "settings.staff_services_select_all": {
  "hinglish": "Sab chuno",
  "english": "Select all",
  "hindi": "सब चुनें"
 },
 "settings.staff_services_clear": {
  "hinglish": "Saaf karo",
  "english": "Clear",
  "hindi": "साफ़ करें"
 },
 "settings.staff_services_selected": {
  "hinglish": "{count} chuni hui",
  "english": "{count} selected",
  "hindi": "{count} चुनी हुई"
 },
 "settings.staff_services_search": {
  "hinglish": "Service dhundho",
  "english": "Search services",
  "hindi": "सेवा खोजें"
 },
 "settings.staff_services_done": {
  "hinglish": "Ho gaya",
  "english": "Done",
  "hindi": "हो गया"
 },
 "settings.staff_services_min_one": {
  "hinglish": "Kam se kam ek service on rahegi",
  "english": "At least one service stays on",
  "hindi": "कम से कम एक सेवा चालू रहेगी"
 },
 "settings.staff_services_no_match": {
  "hinglish": "Koi service nahi mili",
  "english": "No service found",
  "hindi": "कोई सेवा नहीं मिली"
 },
 "settings.break_title": {
  "hinglish": "{name} ka break",
  "english": "{name}'s break",
  "hindi": "{name} का ब्रेक"
 },
 "settings.break_start_label": {
  "hinglish": "Break shuru",
  "english": "Break starts",
  "hindi": "ब्रेक शुरू"
 },
 "settings.break_end": {
  "hinglish": "Break khatm",
  "english": "Break ends",
  "hindi": "ब्रेक खत्म"
 },
 "settings.break_save": {
  "hinglish": "Break save karo",
  "english": "Save break",
  "hindi": "ब्रेक सेव करें"
 },
 "settings.break_note": {
  "hinglish": "Break roz same. Khali chhodo to break hat jayega.",
  "english": "Same break every day. Leave empty to remove.",
  "hindi": "ब्रेक रोज़ एक जैसा। खाली छोड़ें तो हट जाएगा।"
 },
 "settings.staff_deactivate": {
  "hinglish": "Staff band karo",
  "english": "Deactivate staff",
  "hindi": "स्टाफ़ बंद करें"
 },
 "settings.staff_deactivate_confirm": {
  "hinglish": "{name} ko band kar dein? Nayi booking inhe nahi milegi.",
  "english": "Deactivate {name}? They will not get new bookings.",
  "hindi": "{name} को बंद कर दें? नई बुकिंग इन्हें नहीं मिलेगी।"
 },
 "settings.closed_day_confirm_suffix": {
  "hinglish": "Phir bhi is din ko band kar dein? Booking waisi ki waisi rahegi — cancel ya reschedule alag se karna hoga.",
  "english": "Close this day anyway? The bookings will stay as they are — cancel or reschedule them separately.",
  "hindi": "फिर भी इस दिन को बंद कर दें? बुकिंग वैसी की वैसी रहेगी — रद्द या समय बदलना अलग से करना होगा।"
 },
 "settings.weekday_confirm_suffix": {
  "hinglish": "Phir bhi ye timing save kar dein? Booking waisi ki waisi rahegi — cancel ya reschedule alag se karna hoga.",
  "english": "Save this timing anyway? The bookings will stay as they are — cancel or reschedule them separately.",
  "hindi": "फिर भी ये टाइमिंग सेव कर दें? बुकिंग वैसी की वैसी रहेगी — रद्द या समय बदलना अलग से करना होगा।"
 },
 "settings.break_confirm_suffix": {
  "hinglish": "Phir bhi ye break laga dein? Booking waisi ki waisi rahegi — cancel ya reschedule alag se karna hoga.",
  "english": "Set this break anyway? The bookings will stay as they are — cancel or reschedule them separately.",
  "hindi": "फिर भी ये ब्रेक लगा दें? बुकिंग वैसी की वैसी रहेगी — रद्द या समय बदलना अलग से करना होगा।"
 },
 "settings.staff_bookings_title": {
  "hinglish": "Booking kise dein?",
  "english": "Who should take the bookings?",
  "hindi": "बुकिंग किसे दें?"
 },
 "settings.staff_bookings_hint": {
  "hinglish": "Chune hue staff ko {name} ki aane wali booking chali jayegi, phir {name} band ho jayega.",
  "english": "{name}'s upcoming bookings will move to the staff you pick, then {name} will be deactivated.",
  "hindi": "चुने हुए स्टाफ़ को {name} की आने वाली बुकिंग चली जाएगी, फिर {name} बंद हो जाएगा।"
 },
 "settings.staff_reassign_none": {
  "hinglish": "Reassign nahi — booking {name} par hi rahe",
  "english": "No reassign — bookings stay with {name}",
  "hindi": "Reassign नहीं — बुकिंग {name} पर ही रहे"
 },
 "settings.staff_no_other_active": {
  "hinglish": "Doosra chalu staff nahi hai — booking isi staff par rahegi, cancel ya reschedule alag se karna hoga.",
  "english": "There is no other active staff — the bookings will stay with this staff member; cancel or reschedule them separately.",
  "hindi": "दूसरा चालू स्टाफ़ नहीं है — बुकिंग इसी स्टाफ़ पर रहेगी, रद्द या समय बदलना अलग से करना होगा।"
 },
 "settings.staff_delete": {
  "hinglish": "Staff delete karo",
  "english": "Delete staff",
  "hindi": "स्टाफ़ delete करें"
 },
 "settings.staff_delete_confirm": {
  "hinglish": "{name} ko delete kar dein? Ye hamesha ke liye hat jayega.",
  "english": "Delete {name}? This removes them permanently.",
  "hindi": "{name} को delete कर दें? यह हमेशा के लिए हट जाएगा।"
 },
 "settings.staff_delete_history_confirm": {
  "hinglish": "{name} ki {count} purani booking hai — delete karne se purana record tootega, isliye delete ki jagah deactivate hoga. Kar dein?",
  "english": "{name} has {count} past booking(s) — deleting would break the old record, so they will be deactivated instead. Continue?",
  "hindi": "{name} की {count} पुरानी बुकिंग है — delete से पुराना रिकॉर्ड टूटेगा, इसलिए deactivate होगा। कर दें?"
 },
 "settings.no_staff": {
  "hinglish": "Abhi koi staff nahi hai",
  "english": "No staff yet",
  "hindi": "अभी कोई स्टाफ़ नहीं है"
 },
 "settings.add_staff_label": {
  "hinglish": "Naya staff jodo",
  "english": "Add new staff",
  "hindi": "नया स्टाफ़ जोड़ें"
 },
 "settings.staff_name_ph": {
  "hinglish": "Staff ka naam",
  "english": "Staff name",
  "hindi": "स्टाफ़ का नाम"
 },
 "settings.staff_owner_only": {
  "hinglish": "Staff jodna sirf owner kar sakta hai.",
  "english": "Only the owner can add staff.",
  "hindi": "स्टाफ़ जोड़ना सिर्फ़ मालिक कर सकता है।"
 },
 "settings.dashboard_access": {
  "hinglish": "Dashboard access",
  "english": "Dashboard access",
  "hindi": "डैशबोर्ड पहुँच"
 },
 "settings.team_login": {
  "hinglish": "Team login",
  "english": "Team login",
  "hindi": "टीम लॉगिन"
 },
 "settings.team_created": {
  "hinglish": "bana {date}",
  "english": "created {date}",
  "hindi": "बना {date}"
 },
 "settings.team_you": {
  "hinglish": "tum",
  "english": "you",
  "hindi": "आप"
 },
 "settings.team_last_login": {
  "hinglish": "Aakhri login: {when}",
  "english": "Last login: {when}",
  "hindi": "आख़िरी लॉगिन: {when}"
 },
 "settings.new_password_suffix": {
  "hinglish": "ka naya password",
  "english": "'s new password",
  "hindi": "का नया पासवर्ड"
 },
 "settings.change_password_btn": {
  "hinglish": "Password badlo",
  "english": "Change password",
  "hindi": "पासवर्ड बदलें"
 },
 "settings.remove_access": {
  "hinglish": "Access hatao",
  "english": "Remove access",
  "hindi": "पहुँच हटाएँ"
 },
 "settings.create_team_login": {
  "hinglish": "Team login banao — username",
  "english": "Create a team login — username",
  "hindi": "टीम लॉगिन बनाएँ — यूज़रनेम"
 },
 "settings.create_team_login_btn": {
  "hinglish": "Team login banao",
  "english": "Create team login",
  "hindi": "टीम लॉगिन बनाएँ"
 },
 "settings.team_note": {
  "hinglish": "Team login se dashboard use ho sakega. Approvals, price aur settings ke badlav sirf owner karega. Koi password bhool jaye to yahin se naya password de do.",
  "english": "Team logins can use the dashboard. Only the owner can change approvals, prices and settings. If someone forgets their password, set a new one from here.",
  "hindi": "टीम लॉगिन से डैशबोर्ड इस्तेमाल होगा। मंज़ूरी, कीमत और सेटिंग्स के बदलाव सिर्फ़ मालिक करेगा। कोई पासवर्ड भूल जाए तो यहीं से नया पासवर्ड दे दें।"
 },
 "settings.access_owner_only": {
  "hinglish": "Dashboard access sirf owner sambhal sakta hai.",
  "english": "Only the owner can manage dashboard access.",
  "hindi": "डैशबोर्ड पहुँच सिर्फ़ मालिक संभाल सकता है।"
 },
 "settings.own_password": {
  "hinglish": "Apna login password",
  "english": "Your login password",
  "hindi": "अपना लॉगिन पासवर्ड"
 },
 "settings.old_password": {
  "hinglish": "Purana password",
  "english": "Old password",
  "hindi": "पुराना पासवर्ड"
 },
 "settings.old_password_ph": {
  "hinglish": "Abhi wala password",
  "english": "Current password",
  "hindi": "अभी वाला पासवर्ड"
 },
 "settings.new_password": {
  "hinglish": "Naya password",
  "english": "New password",
  "hindi": "नया पासवर्ड"
 },
 "settings.new_password_ph": {
  "hinglish": "Naya password (kam se kam 8 akshar)",
  "english": "New password (at least 8 characters)",
  "hindi": "नया पासवर्ड (कम से कम 8 अक्षर)"
 },
 "settings.new_password2": {
  "hinglish": "Naya password dobara likho",
  "english": "Type the new password again",
  "hindi": "नया पासवर्ड फिर लिखें"
 },
 "settings.new_password2_ph": {
  "hinglish": "Wahi naya password dobara",
  "english": "Same new password again",
  "hindi": "वही नया पासवर्ड दोबारा"
 },
 "settings.password_note": {
  "hinglish": "Password badalne ke baad is device ka login chalta rahega; naya login naye password se hoga.",
  "english": "After changing the password, this device stays logged in; new logins will use the new password.",
  "hindi": "पासवर्ड बदलने के बाद इस डिवाइस का लॉगिन चलता रहेगा; नया लॉगिन नए पासवर्ड से होगा।"
 },
 "settings.data_security": {
  "hinglish": "Data aur suraksha",
  "english": "Data and security",
  "hindi": "डेटा और सुरक्षा"
 },
 "settings.open_test_chat": {
  "hinglish": "Test Chat kholo",
  "english": "Open Test Chat",
  "hindi": "टेस्ट चैट खोलें"
 },
 "settings.see_onboarding": {
  "hinglish": "Onboarding dekho",
  "english": "See onboarding",
  "hindi": "ऑनबोर्डिंग देखें"
 },
 "settings.see_onboarding_sub": {
  "hinglish": "Setup ke 4 kadam",
  "english": "The 4 setup steps",
  "hindi": "सेटअप के 4 चरण"
 },
 "settings.ai_off_confirm": {
  "hinglish": "AI band kar dein? Customer ke message Handoff queue me aayenge, AI jawab nahi dega.",
  "english": "Turn AI off? Customer messages will go to the Handoff queue; AI will not reply.",
  "hindi": "AI बंद कर दें? ग्राहक के मैसेज हैंडऑफ़ कतार में आएंगे, AI जवाब नहीं देगा।"
 },
 "settings.staff_active": {
  "hinglish": "Chalu",
  "english": "Active",
  "hindi": "चालू"
 },
 "settings.staff_inactive": {
  "hinglish": "Band",
  "english": "Inactive",
  "hindi": "बंद"
 }
};

const EXTRA: Record<string, Record<Lang, string>> = {
  saved: { hinglish: 'Save ho gaya', english: 'Saved', hindi: 'सेव हो गया' },
  edit: { hinglish: 'Edit', english: 'Edit', hindi: 'बदलें' },
  biz_name: { hinglish: 'Business naam', english: 'Business name', hindi: 'बिज़नेस का नाम' },
  phone: { hinglish: 'Phone', english: 'Phone', hindi: 'फ़ोन' },
  phone_ph: { hinglish: 'Apna business phone', english: 'Your business phone', hindi: 'अपना बिज़नेस फ़ोन' },
  address: { hinglish: 'Address', english: 'Address', hindi: 'पता' },
  address_ph: { hinglish: 'Dukaan ka address', english: 'Shop address', hindi: 'दुकान का पता' },
  logo_web: {
    hinglish: 'Logo web dashboard se lagta hai — app me abhi logo upload nahi hai.',
    english: 'The logo is set from the web dashboard — logo upload is not in the app yet.',
    hindi: 'लोगो वेब डैशबोर्ड से लगता है — ऐप में अभी लोगो अपलोड नहीं है।',
  },
  wa_web_note: {
    hinglish: 'WhatsApp connect/change web dashboard se hota hai — app me sirf asal status dikhta hai.',
    english: 'WhatsApp connect/change happens on the web dashboard — the app only shows the real status.',
    hindi: 'WhatsApp कनेक्ट/बदलाव वेब डैशबोर्ड से होता है — ऐप में सिर्फ़ असली स्थिति दिखती है।',
  },
  on: { hinglish: 'Chalu', english: 'On', hindi: 'चालू' },
  off: { hinglish: 'Band', english: 'Off', hindi: 'बंद' },
  morning_sub: {
    hinglish: 'Subah 9 baje owner report aur lead alert — din me ek baar',
    english: 'Owner report and lead alert at 9 AM — once a day',
    hindi: 'सुबह 9 बजे मालिक रिपोर्ट और लीड अलर्ट — दिन में एक बार',
  },
  add_staff: { hinglish: 'Staff jodo', english: 'Add staff', hindi: 'स्टाफ़ जोड़ें' },
  username_ph: { hinglish: 'Username (3-32 akshar)', english: 'Username (3-32 characters)', hindi: 'यूज़रनेम (3-32 अक्षर)' },
  password: { hinglish: 'Password', english: 'Password', hindi: 'पासवर्ड' },
  password_ph: { hinglish: 'Password (kam se kam 8 akshar)', english: 'Password (at least 8 characters)', hindi: 'पासवर्ड (कम से कम 8 अक्षर)' },
  password2: { hinglish: 'Password dobara likho', english: 'Type the password again', hindi: 'पासवर्ड दोबारा लिखें' },
  password2_ph: { hinglish: 'Wahi password dobara', english: 'Same password again', hindi: 'वही पासवर्ड दोबारा' },
  pw_mismatch: { hinglish: 'Dono password ek jaise nahi hain', english: 'The two passwords do not match', hindi: 'दोनों पासवर्ड एक जैसे नहीं हैं' },
  pw_short: { hinglish: 'Password kam se kam 8 akshar ka rakho', english: 'Password must be at least 8 characters', hindi: 'पासवर्ड कम से कम 8 अक्षर का रखें' },
  required: { hinglish: 'Ye khana bharna zaroori hai', english: 'This field is required', hindi: 'यह खाना भरना ज़रूरी है' },
  bad_time: { hinglish: 'Time HH:MM me likho, jaise 10:00', english: 'Write time as HH:MM, e.g. 10:00', hindi: 'समय HH:MM में लिखें, जैसे 10:00' },
  bad_date: { hinglish: 'Date YYYY-MM-DD me likho, jaise 2026-12-31', english: 'Write date as YYYY-MM-DD, e.g. 2026-12-31', hindi: 'तारीख़ YYYY-MM-DD में लिखें, जैसे 2026-12-31' },
  bad_number: { hinglish: 'Sahi number likho', english: 'Enter a valid number', hindi: 'सही नंबर लिखें' },
  team_remove_confirm: {
    hinglish: '{username} ka dashboard access hata dein? Iske baad ye login nahi kar payega.',
    english: 'Remove dashboard access for {username}? They will not be able to log in after this.',
    hindi: '{username} का डैशबोर्ड एक्सेस हटा दें? इसके बाद यह लॉगिन नहीं कर पाएगा।',
  },
  data_note: {
    hinglish: 'Customer ka data sirf tumhare business ke liye hai — doosre business ka data kabhi nahi dikhta.',
    english: "Customer data is only for your business — another business's data is never shown.",
    hindi: 'ग्राहक का डेटा सिर्फ़ आपके बिज़नेस के लिए है — दूसरे बिज़नेस का डेटा कभी नहीं दिखता।',
  },
  back: { hinglish: 'Peeche', english: 'Back', hindi: 'पीछे' },
  owner_only: { hinglish: 'Sirf owner badal sakta hai', english: 'Only the owner can change this', hindi: 'सिर्फ़ मालिक बदल सकता है' },
  test_chat_sub: { hinglish: 'AI employee ko khud parakho', english: 'Test the AI employee yourself', hindi: 'AI कर्मचारी को ख़ुद परखें' },
  change_number: { hinglish: 'Number badlo', english: 'Change number', hindi: 'नंबर बदलें' },
  connect_number: { hinglish: 'Number jodo', english: 'Connect number', hindi: 'नंबर जोड़ें' },
  number_id_label: { hinglish: 'Meta Phone Number ID', english: 'Meta Phone Number ID', hindi: 'Meta Phone Number ID' },
  number_id_ph: { hinglish: 'Sirf ank, jaise 123456789012345', english: 'Digits only, e.g. 123456789012345', hindi: 'सिर्फ़ अंक, जैसे 123456789012345' },
  wa_remove_confirm: {
    hinglish: 'WhatsApp number hata dein? Iske baad bot is number par jawab nahi de payega.',
    english: 'Remove the WhatsApp number? The bot will not be able to reply on this number after this.',
    hindi: 'WhatsApp नंबर हटा दें? इसके बाद बॉट इस नंबर पर जवाब नहीं दे पाएगा।',
  },
  choose_date: { hinglish: 'Date chuno', english: 'Choose a date', hindi: 'तारीख़ चुनें' },
  choose_time: { hinglish: 'Time chuno', english: 'Choose a time', hindi: 'समय चुनें' },
  add: { hinglish: 'Jodo', english: 'Add', hindi: 'जोड़ें' },
  activate_staff: { hinglish: 'Staff chalu karo', english: 'Activate staff', hindi: 'स्टाफ़ चालू करें' },
  break_remove: { hinglish: 'Break hatao', english: 'Remove break', hindi: 'ब्रेक हटाएँ' },
  voice_sub_live: {
    hinglish: 'Voice note ka jawab voice me',
    english: 'Replies to voice notes by voice',
    hindi: 'आवाज़ नोट का जवाब आवाज़ में',
  },
  hours_order: {
    hinglish: 'Band hone ka time khulne ke time se baad rakho',
    english: 'Closing time must be after opening time',
    hindi: 'बंद होने का समय खुलने के समय से बाद रखें',
  },
  google_disconnect_confirm: {
    hinglish: 'Google {service} disconnect karein? Iske baad Sheet/Calendar update nahi hoga.',
    english: 'Disconnect Google {service}? Sheet/Calendar will stop updating after this.',
    hindi: 'Google {service} डिस्कनेक्ट करें? इसके बाद Sheet/Calendar अपडेट नहीं होगा।',
  },
  holiday_remove_confirm: {
    hinglish: '{label} ki chhutti hata dein? Us din booking phir khul jayegi.',
    english: 'Remove the {label} holiday? Bookings will open that day again.',
    hindi: '{label} की छुट्टी हटा दें? उस दिन बुकिंग फिर खुल जाएगी।',
  },
  holiday_name_ph: {
    hinglish: 'Holiday ka naam (jaise Christmas)',
    english: 'Holiday name (e.g. Christmas)',
    hindi: 'छुट्टी का नाम (जैसे Christmas)',
  },
  minute_word: { hinglish: 'minute', english: 'minutes', hindi: 'मिनट' },
  fail_word: { hinglish: 'fail', english: 'failed', hindi: 'फ़ेल' },
  photo_sub_honest: {
    hinglish: 'Sirf caption ka text padhe, photo nahi',
    english: 'Reads caption text only, not the photo',
    hindi: 'सिर्फ़ कैप्शन का टेक्स्ट पढ़े, फ़ोटो नहीं',
  },
};

// --- Defensive data reading: backend field naam thode alag ho sakte
// hain, isliye har value kai sambhav naamon se padhi jati hai. ---
type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (o: Obj, ...keys: string[]): string => {
  for (const k of keys) if (typeof o[k] === 'string' && o[k]) return o[k] as string;
  for (const k of keys) if (typeof o[k] === 'number') return String(o[k]);
  return '';
};
const num = (o: Obj, ...keys: string[]): number | null => {
  for (const k of keys) {
    if (typeof o[k] === 'number' && Number.isFinite(o[k])) return o[k] as number;
    if (typeof o[k] === 'string' && o[k] !== '' && Number.isFinite(Number(o[k]))) return Number(o[k]);
  }
  return null;
};
const bool = (o: Obj, ...keys: string[]): boolean | null => {
  for (const k of keys) {
    if (typeof o[k] === 'boolean') return o[k] as boolean;
    if (o[k] === 1 || o[k] === '1' || o[k] === 'true') return true;
    if (o[k] === 0 || o[k] === '0' || o[k] === 'false') return false;
  }
  return null;
};

interface HourRow { key: string; label: string; open: string; close: string; closed: boolean; half: boolean }
const DAYS: [string, string][] = [
  ['mon', 'Monday'], ['tue', 'Tuesday'], ['wed', 'Wednesday'], ['thu', 'Thursday'],
  ['fri', 'Friday'], ['sat', 'Saturday'], ['sun', 'Sunday'],
];
function parseHours(raw: unknown): HourRow[] {
  const rows = Array.isArray(raw) ? raw : arr(obj(raw).rows ?? obj(raw).days);
  const byKey = new Map<string, Obj>();
  rows.forEach((r, i) => {
    const o = obj(r);
    const key = str(o, 'key', 'day', 'weekday').toLowerCase().slice(0, 3) || DAYS[i]?.[0] || '';
    if (key) byKey.set(key, o);
  });
  if (!Array.isArray(raw) && raw && typeof raw === 'object') {
    for (const [k, v] of Object.entries(obj(raw))) {
      if (v && typeof v === 'object') byKey.set(k.toLowerCase().slice(0, 3), obj(v));
    }
  }
  return DAYS.map(([key, label]) => {
    const o = byKey.get(key) ?? {};
    return {
      key,
      label: str(o, 'label', 'day_label') || label,
      open: str(o, 'open', 'open_time', 'opens_at') || '10:00',
      close: str(o, 'close', 'close_time', 'closes_at') || '19:00',
      closed: bool(o, 'closed', 'is_closed') ?? false,
      half: bool(o, 'half', 'half_day') ?? false,
    };
  });
}

interface StaffItem {
  id: string; name: string; active: boolean; stateLabel: string; timing: string;
  breakStart: string; breakEnd: string; serviceIds: string[];
  bookingCount: number;
}
interface TeamItem {
  id: string; username: string; role: string; roleLabel: string;
  created: string; lastLogin: string; isSelf: boolean;
}

// Audit-2: 409 confirm wale jawab (booking list ke saath) code se
// pehchano — message me asal booking list aati hai, wahi popup me
// dikhegi, apni taraf se list invent nahi hogi.
const apiErrorCode = (e: unknown): string => {
  const o = obj(e);
  return typeof o.code === 'string' ? o.code : '';
};
const apiErrorMessage = (e: unknown): string => {
  const o = obj(e);
  return typeof o.message === 'string' && o.message ? o.message : '';
};

const TIME_RE = /^([01]\d|2[0-3]):[0-5]\d$/;

export function SettingsScreen({
  onBack,
  onOpenTestChat,
  onOpenSetup,
  onLogout,
}: {
  onBack?: () => void;
  onOpenTestChat?: () => void;
  onOpenSetup?: () => void;
  onLogout?: () => void;
} = {}) {
  const { lang, setLang, t } = useI18n();
  const { showToast } = useToast();
  const actionError = useActionError();
  const qc = useQueryClient();
  const { state, refreshBusiness } = useSession();
  const user = state.status === 'signedIn' ? state.user : null;
  // Role session se pakka; role na mile to owner (purana session).
  const isOwner = state.status === 'signedIn' && state.role === 'owner';

  const s = useCallback(
    (key: string, vars?: Record<string, string>) => {
      let text = STRINGS[key]?.[lang] ?? EXTRA[key]?.[lang] ?? STRINGS[key]?.english ?? EXTRA[key]?.english;
      if (!text) return t(key, vars);
      if (vars) for (const [k, v] of Object.entries(vars)) text = text.replaceAll(`{${k}}`, v);
      return text;
    },
    [lang, t],
  );

  // Audit3-D: recovery email + do-device warning.
  const [recoveryEmail, setRecoveryEmailText] = useState('');
  const [sessionWarning, setSessionWarning] = useState<string | null>(null);
  useEffect(() => {
    void fetchSessions()
      .then((r) => {
        if (r.conflict_warning) {
          setSessionWarning(r.message ?? t('session.conflict'));
        }
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const q = useQuery({
    queryKey: ['settings'],
    queryFn: () => apiRequest<Obj>('/settings'),
    // Team ko poori settings nahi chahiye — sirf apna password.
    // Query band rahegi to owner wali jaankari phone par aayegi
    // hi nahi, aur password wala hissa iske bina bhi chalega.
    enabled: isOwner,
  });
  const data = obj(q.data);
  const profile = obj(data.profile ?? data.business);
  const whatsapp = obj(data.whatsapp ?? data.wa);
  const togglesSrc = { ...obj(data.ai), ...obj(data.notifications), ...obj(data.toggles) };
  const bookingSrc = { ...data, ...obj(data.booking) };
  const prefs = { ...data, ...obj(data.preferences), ...obj(data.ui_preferences), ...obj(data.sound_motion) };

  const bizType = str(profile, 'biz_type', 'type', 'business_type') || str(data, 'biz_type', 'type') || 'salon';
  const staff: StaffItem[] = arr(data.staff).map((r) => {
    const o = obj(r);
    const active = bool(o, 'active', 'is_active') ?? true;
    return {
      id: str(o, 'id'),
      name: str(o, 'name'),
      active,
      stateLabel: str(o, 'state_label') || s(active ? 'settings.staff_active' : 'settings.staff_inactive'),
      timing: str(o, 'timing_label', 'timing'),
      breakStart: str(o, 'break_start'),
      breakEnd: str(o, 'break_end'),
      serviceIds: arr(o.service_ids).map(String),
      bookingCount: Number(o.booking_count ?? 0) || 0,
    };
  });
  const servicesAll = arr(data.services_all ?? data.services).map((r) => {
    const o = obj(r);
    return { id: str(o, 'id'), name: str(o, 'name'), price: Number(o.price_inr ?? 0) || 0 };
  }).filter((x) => x.id && x.name);
  const unmapped = arr(data.unmapped_services).map(String).filter(Boolean);
  // Payload ka asal naam closed_dates_rows hai ({date,label}) —
  // pehle closed_days padha ja raha tha, isliye added holiday
  // list me kabhi dikhta hi nahi tha (27 Dec fix).
  const closedDays = arr(data.closed_dates_rows ?? data.closed_dates).map((r) =>
    typeof r === 'string' ? { date: r, label: r } : { date: str(obj(r), 'date', 'closed_date'), label: str(obj(r), 'holiday_label', 'label', 'date', 'closed_date') },
  ).filter((x) => x.date);
  const team: TeamItem[] = arr(data.team ?? data.team_logins).map((r) => {
    const o = obj(r);
    const role = str(o, 'role') || 'staff';
    return {
      id: str(o, 'id'),
      username: str(o, 'username'),
      role,
      roleLabel: str(o, 'role_label') || (role === 'owner' ? 'Admin' : 'Dashboard access'),
      created: str(o, 'created_label', 'created_at'),
      lastLogin: str(o, 'last_login_label', 'last_login_at') || '—',
      isSelf: bool(o, 'is_self') ?? (!!user && str(o, 'username') === user.username),
    };
  });

  // Form state — data aate hi ek baar bharta hai; save ke baad refetch
  // user ke aadhe badlav ko nahi udata.
  const [profileEdit, setProfileEdit] = useState(false);
  const [pName, setPName] = useState('');
  const [pPhone, setPPhone] = useState('');
  const [pAddress, setPAddress] = useState('');
  const [pType, setPType] = useState('salon');
  const [audience, setAudience] = useState('');
  const [hours, setHours] = useState<HourRow[]>(() => parseHours(null));
  const [tg, setTg] = useState({
    ai: true, reminder: true, memory: false, voice: false, photo: false,
    approval: true, lead: true, handoff: true, morning: true,
  });
  const [discount, setDiscount] = useState<number | null>(null);
  const [minLead, setMinLead] = useState('');
  const [bufferMin, setBufferMin] = useState('');
  const [newHoliday, setNewHoliday] = useState<Date | null>(null);
  const [newHolidayLabel, setNewHolidayLabel] = useState('');
  const [waChangeOpen, setWaChangeOpen] = useState(false);
  const [waNumberId, setWaNumberId] = useState('');
  // Audit-3: backend ka proof code owner ko dikhana lazmi hai —
  // code na dikhe to claim kabhi approve nahi hoga.
  const [waClaimCode, setWaClaimCode] = useState('');
  const [waClaimMsg, setWaClaimMsg] = useState('');
  const [newStaff, setNewStaff] = useState('');
  const [staffEdits, setStaffEdits] = useState<Record<string, { breakStart: string; breakEnd: string; serviceIds: string[] }>>({});
  // Staff services picker (approved design 1 Jan): card par sirf
  // summary, chunav bottom sheet me. Khaali serviceIds ka matlab
  // purana hi hai — sab services (backend: khaali list = sab
  // eligible). Clear wahi khaali list bhejta hai, Select all
  // saari ids tick karta hai.
  const [svcSheetStaffId, setSvcSheetStaffId] = useState<string | null>(null);
  const [svcSearch, setSvcSearch] = useState('');
  const [teamUser, setTeamUser] = useState('');
  const [teamPw, setTeamPw] = useState('');
  const [teamPw2, setTeamPw2] = useState('');
  const [teamPwEdits, setTeamPwEdits] = useState<Record<string, { pw: string; pw2: string; open: boolean }>>({});
  const [curPw, setCurPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [newPw2, setNewPw2] = useState('');
  const [sound, setSound] = useState(true);
  const [volume, setVolume] = useState(70);
  const [motion, setMotion] = useState<'full' | 'kam'>('full');
  const [confirm, setConfirm] = useState<{ message: string; danger?: boolean; run: () => Promise<void> } | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  // Audit-2: staff deactivate par 409 (aane wali booking) aaye to
  // booking list + reassign picker wala popup. picked alag hai
  // taaki "reassign nahi" bhi ek saaf chunaav ho, galti se khaali
  // confirm na ho jaye.
  const [staffBookings, setStaffBookings] = useState<{
    staffId: string; staffName: string; message: string;
    reassignId: string | null; picked: boolean; busy: boolean;
  } | null>(null);
  // Crop ke baad preview — Upload dabane se pehle logo kaisa
  // lagega, wahi dikhta hai (other apps jaisa flow).
  const [pendingLogo, setPendingLogo] = useState<{
    uri: string; name: string; mimeType: string; size: number;
  } | null>(null);
  const [logoBusy, setLogoBusy] = useState(false);
  // Upload/remove ke turant baad wahi logo dikhe — settings query
  // refetch ka intezaar nahi. null = server/session wala logo_url.
  const [localLogoUrl, setLocalLogoUrl] = useState<string | null>(null);

  const inited = useRef(false);
  useEffect(() => {
    if (!q.data || inited.current) return;
    inited.current = true;
    setPName(str(profile, 'name', 'business_name'));
    setPPhone(str(profile, 'phone'));
    setPAddress(str(profile, 'address'));
    setPType(bizType);
    setAudience(str(profile, 'audience') || str(data, 'audience'));
    setHours(parseHours(data.hours_rows ?? data.hours ?? data.working_hours));
    setTg({
      ai: bool(togglesSrc, 'ai_active', 'ai_enabled', 'enabled') ?? true,
      reminder: bool(togglesSrc, 'reminder', 'reminders') ?? true,
      memory: bool(togglesSrc, 'memory') ?? false,
      voice: bool(togglesSrc, 'voice') ?? false,
      photo: bool(togglesSrc, 'photo') ?? false,
      approval: bool(togglesSrc, 'approval_alert') ?? true,
      lead: bool(togglesSrc, 'lead_alert') ?? true,
      handoff: bool(togglesSrc, 'handoff_alert') ?? true,
      morning: bool(togglesSrc, 'morning_report') ?? true,
    });
    // Percent limit hi sach hai; purani ₹ wali key kabhi nahi
    // padhni (500 kabhi 500% na dikhe). Hadd 50%.
    const discPct = num(data, 'discount_limit_percent')
      ?? num(togglesSrc, 'discount_limit_percent');
    setDiscount(discPct === null ? null : Math.max(0, Math.min(50, discPct)));
    const lead0 = num(bookingSrc, 'min_lead_minutes', 'booking_min_lead_minutes');
    const buf0 = num(bookingSrc, 'buffer_min', 'booking_buffer_min');
    setMinLead(lead0 === null ? '' : String(lead0));
    setBufferMin(buf0 === null ? '' : String(buf0));
    const vol = num(prefs, 'volume', 'sound_volume');
    if (vol !== null) setVolume(Math.min(100, Math.max(0, vol)));
    const mot = str(prefs, 'motion');
    if (mot === 'kam' || mot === 'less') setMotion('kam');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.data]);

  useEffect(() => {
    isSoundOn().then(setSound).catch(() => undefined);
    AsyncStorage.multiGet(['m7.sound_volume', 'm7.motion'])
      .then((pairs) => {
        for (const [k, v] of pairs) {
          if (k === 'm7.sound_volume' && v && Number.isFinite(Number(v))) setVolume(Math.min(100, Math.max(0, Number(v))));
          if (k === 'm7.motion' && (v === 'kam' || v === 'full')) setMotion(v);
        }
      })
      .catch(() => undefined);
  }, []);

  // Har action ka apna busy/success/error — double-tap lock ref se.
  const [btnState, setBtnState] = useState<Record<string, FxButtonState>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const lock = useRef(new Set<string>());
  const run = useCallback(
    async (
      key: string,
      fn: () => Promise<void>,
      successMsg?: string,
      // Audit-2: true lautaye to error yahin sambhal liya
      // gaya (jaise 409 par confirm popup) — laal error
      // line/toast nahi aayega. PC pack: string ho to wo
      // errKey hai, error usi key par dikhega.
      onErrorOrErrKey?:
        | ((e: unknown) => boolean)
        | string,
    ): Promise<boolean> => {
      const onError =
        typeof onErrorOrErrKey === 'function'
          ? onErrorOrErrKey
          : undefined;
      const errKey =
        typeof onErrorOrErrKey === 'string'
          ? onErrorOrErrKey
          : undefined;
      if (lock.current.has(key)) return false;
      lock.current.add(key);
      setErrors((e) => ({ ...e, [errKey ?? key]: '' }));
      setBtnState((b) => ({ ...b, [key]: 'busy' }));
      try {
        await fn();
        setBtnState((b) => ({ ...b, [key]: 'success' }));
        showToast(successMsg ?? s('saved'), 'success');
        void qc.invalidateQueries({ queryKey: ['settings'] });
        setTimeout(() => setBtnState((b) => ({ ...b, [key]: 'idle' })), 1000);
        return true;
      } catch (e) {
        setBtnState((b) => ({ ...b, [key]: 'idle' }));
        if (onError?.(e)) return false;
        const msg = actionError(e);
        setErrors((prev) => ({ ...prev, [errKey ?? key]: msg }));
        void playSound('error');
        return false;
      } finally {
        lock.current.delete(key);
      }
    },
    [actionError, qc, s, showToast],
  );
  const fail = (key: string, msg: string) => {
    setErrors((e) => ({ ...e, [key]: msg }));
    void playSound('error');
  };

  // Audit-2: weekday band karne par us din ki aane wali booking
  // ho to backend 409 weekday_has_bookings deta hai, message me
  // booking list hoti hai. Wahi list ConfirmPopup me dikhao;
  // owner confirm kare to confirm_with_bookings:true ke saath
  // wahi hours dobara bhejo (band din wala hi niyam).
  const saveHours = (
    confirmWithBookings: boolean,
    hoursPayload?: Record<string, [string, string] | null>,
  ): Promise<boolean> => {
    const payload = hoursPayload
      ?? Object.fromEntries(
        hours.map((h) => [h.key, h.closed ? null : [h.open, h.close]]),
      ) as Record<string, [string, string] | null>;
    return run(
      'hours',
      async () => {
        await apiRequest('/settings/hours', {
          method: 'POST',
          body: {
            hours: payload,
            ...(confirmWithBookings
              ? { confirm_with_bookings: true }
              : {}),
          },
        });
      },
      undefined,
      (e) => {
        if (
          !confirmWithBookings
          && apiErrorCode(e) === 'weekday_has_bookings'
        ) {
          setConfirm({
            message:
              `${apiErrorMessage(e)}\n\n`
              + s('settings.weekday_confirm_suffix'),
            danger: true,
            run: async () => {
              await saveHours(true, payload);
            },
          });
          return true;
        }
        return false;
      },
    );
  };

  // Audit-2 (16/17): band din par booking ho to backend 409
  // closed_day_has_bookings deta hai, message me booking list
  // hoti hai. Wahi list popup me dikhao; owner confirm kare to
  // confirm_with_bookings:true ke saath wahi request dobara.
  const addClosedDay = (
    closedDate: string,
    label: string | undefined,
    confirmWithBookings: boolean,
  ): Promise<boolean> =>
    run(
      'holiday',
      async () => {
        await apiRequest('/settings/closed-dates', {
          method: 'POST',
          body: {
            closed_date: closedDate,
            label,
            ...(confirmWithBookings
              ? { confirm_with_bookings: true }
              : {}),
          },
        });
        setNewHoliday(null);
        setNewHolidayLabel('');
      },
      undefined,
      (e) => {
        if (
          !confirmWithBookings
          && apiErrorCode(e) === 'closed_day_has_bookings'
        ) {
          setConfirm({
            message:
              `${apiErrorMessage(e)}\n\n`
              + s('settings.closed_day_confirm_suffix'),
            danger: true,
            run: async () => {
              await addClosedDay(closedDate, label, true);
            },
          });
          return true;
        }
        return false;
      },
    );

  // Audit-2 (16/17): staff band karne par aane wali booking ho
  // to backend 409 staff_has_bookings deta hai (list message
  // me). Popup me list + chalu staff ka reassign picker dikhta
  // hai; confirm par confirm_with_bookings:true aur chuna ho
  // to reassign_to_staff_id saath jata hai.
  const deactivateStaff = (
    staffId: string,
    staffName: string,
    confirmWithBookings: boolean,
    reassignId: string | null,
  ): Promise<boolean> =>
    run(
      `staff-del-${staffId}`,
      async () => {
        await apiRequest(`/settings/staff/${staffId}/deactivate`, {
          method: 'POST',
          body: {
            ...(confirmWithBookings
              ? { confirm_with_bookings: true }
              : {}),
            ...(reassignId
              ? { reassign_to_staff_id: Number(reassignId) }
              : {}),
          },
        });
      },
      undefined,
      (e) => {
        if (
          !confirmWithBookings
          && apiErrorCode(e) === 'staff_has_bookings'
        ) {
          // Pehla confirm popup band hone ke baad hi ye popup
          // khule — do Modal ek saath khulne par iOS doosra
          // dikhata hi nahi.
          setTimeout(() => setStaffBookings({
            staffId,
            staffName,
            message: apiErrorMessage(e),
            reassignId: null,
            picked: false,
            busy: false,
          }), 350);
          return true;
        }
        return false;
      },
    );

  // Audit3-C: break samay me aane wali booking ho to backend
  // 409 break_has_bookings deta hai (list message me). Wahi
  // list ConfirmPopup me dikhao; owner confirm kare to
  // confirm_with_bookings:true ke saath wahi break dobara.
  const saveBreak = (
    staffId: string,
    breakStart: string,
    breakEnd: string,
    confirmWithBookings: boolean,
  ): Promise<boolean> =>
    run(
      `staff-break-${staffId}`,
      async () => {
        await apiRequest(`/settings/staff/${staffId}/breaks`, {
          method: 'POST',
          body: {
            break_start: breakStart || null,
            break_end: breakEnd || null,
            ...(confirmWithBookings
              ? { confirm_with_bookings: true }
              : {}),
          },
        });
      },
      undefined,
      (e) => {
        if (
          !confirmWithBookings
          && apiErrorCode(e) === 'break_has_bookings'
        ) {
          setConfirm({
            message:
              `${apiErrorMessage(e)}\n\n`
              + s('settings.break_confirm_suffix'),
            danger: true,
            run: async () => {
              await saveBreak(staffId, breakStart, breakEnd, true);
            },
          });
          return true;
        }
        return false;
      },
    );

  // Logo: photo chuno -> crop screen (1:1, gol ghare me set karo)
  // -> preview -> Upload. Seedha upload nahi hota.
  const pickLogo = async () => {
    setErrors((e) => ({ ...e, logo: '' }));
    try {
      const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!perm.granted) {
        fail('logo', s('settings.logo_permission'));
        return;
      }
      const picked = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        allowsEditing: true,
        aspect: [1, 1],
        quality: 0.85,
        selectionLimit: 1,
      });
      if (picked.canceled || !picked.assets?.length) return;
      const asset = picked.assets[0];
      const mime = asset.mimeType ?? 'image/jpeg';
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(mime)) {
        fail('logo', s('settings.logo_bad_type'));
        return;
      }
      const ext = mime === 'image/png' ? 'png' : mime === 'image/webp' ? 'webp' : 'jpg';
      setPendingLogo({
        uri: asset.uri,
        name: asset.fileName ?? `logo.${ext}`,
        mimeType: mime,
        size: asset.fileSize ?? 0,
      });
    } catch (e) {
      fail('logo', actionError(e));
    }
  };
  const uploadPendingLogo = async () => {
    if (!pendingLogo || logoBusy) return;
    if (pendingLogo.size > 1024 * 1024) {
      fail('logo', s('settings.logo_too_big', {
        size: `${(pendingLogo.size / (1024 * 1024)).toFixed(1)} MB`,
      }));
      return;
    }
    setLogoBusy(true);
    const ok = await run('logo', async () => {
      const res = await apiUpload<Obj>('/settings/logo', async () => {
        const form = new FormData();
        await appendFilePart(form, 'file', pendingLogo, pendingLogo.mimeType);
        return form;
      });
      const uploadedLogoUrl = str(obj(res.business), 'logo_url');
      setLocalLogoUrl(uploadedLogoUrl || pendingLogo.uri);
      await refreshBusiness(uploadedLogoUrl || undefined);
    }, s('settings.logo_saved'));
    setLogoBusy(false);
    if (ok) setPendingLogo(null);
  };
  const removeLogo = () => {
    setConfirm({
      message: s('settings.logo_remove_confirm'),
      danger: true,
      run: async () => {
        await run('logo-remove', async () => {
          await apiRequest('/settings/logo/remove', { method: 'POST', body: {} });
          setLocalLogoUrl('');
          await refreshBusiness('');
        }, s('settings.logo_removed'));
      },
    });
  };

  // M7 Step 7 Google connect: button -> Google ka Allow page ->
  // wapas aane par Settings khud taza (poll), Connected dikhega.
  const googlePoll = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(() => () => {
    if (googlePoll.current) clearInterval(googlePoll.current);
  }, []);
  const connectGoogle = (service: 'sheet' | 'calendar') => {
    // Setup pending ho to API call hi nahi — ek hi saaf message,
    // generic error Sheet/Calendar dono par do baar nahi.
    if (!(bool(obj(data.google), 'configured') ?? false)) {
      setErrors((e) => ({ ...e, google: '', 'google-sheet': '', 'google-calendar': '' }));
      showToast(s('settings.google_setup_pending'), 'error');
      return;
    }
    void run(`google-${service}`, async () => {
      const res = await apiRequest<Obj>('/settings/google/connect-url', {
        method: 'POST',
        body: { service },
      });
      const url = str(res, 'url');
      if (url) {
        await Linking.openURL(url);
        if (googlePoll.current) clearInterval(googlePoll.current);
        let tries = 0;
        googlePoll.current = setInterval(() => {
          tries += 1;
          void qc.invalidateQueries({ queryKey: ['settings'] });
          if (tries >= 40 && googlePoll.current) {
            clearInterval(googlePoll.current);
            googlePoll.current = null;
          }
        }, 3000);
      }
    }, undefined, 'google');
  };
  const disconnectGoogle = (service: 'sheet' | 'calendar') => {
    setConfirm({
      message: s('google_disconnect_confirm', {
        service: s(service === 'sheet' ? 'settings.google_sheet' : 'settings.google_calendar'),
      }),
      danger: true,
      run: async () => {
        await run(`google-off-${service}`, async () => {
          await apiRequest('/settings/google/disconnect', {
            method: 'POST',
            body: { service },
          });
        });
      },
    });
  };

  // Auto-save (point 5/9): chip/toggle tap = turant POST, alag
  // Save button nahi. Fail ho to purani value wapas dikhegi.
  const toggleSeq = useRef<Record<string, number>>({});
  const saveToggle = (field: string, key: keyof typeof tg, value: boolean) => {
    const prev = tg[key];
    const seq = (toggleSeq.current[field] ?? 0) + 1;
    toggleSeq.current[field] = seq;
    setTg((p) => ({ ...p, [key]: value }));
    void run(`toggle-${field}-${seq}`, async () => {
      await apiRequest('/settings/toggles', { method: 'POST', body: { [field]: value } });
    }).then((ok) => {
      // Sirf sabse naya toggle fail ho tabhi revert — purane
      // request ka fail naye toggle ko ulta nahi karega.
      if (!ok && toggleSeq.current[field] === seq) {
        setTg((p) => ({ ...p, [key]: prev }));
      }
    });
  };
  const chipSeq = useRef(0);
  const saveChip = (body: Record<string, string>, revert: () => void) => {
    const seq = chipSeq.current + 1;
    chipSeq.current = seq;
    void run(`profile-${seq}`, async () => {
      await apiRequest('/settings/profile', { method: 'POST', body });
    }).then((ok) => {
      if (!ok && chipSeq.current === seq) revert();
    });
  };
  // Discount stepper / device prefs: har tap par POST na mare,
  // 600ms ruk kar ek save (auto-save hi hai, Save button nahi).
  const debounceRef = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const debounced = (key: string, fn: () => void) => {
    clearTimeout(debounceRef.current[key]);
    debounceRef.current[key] = setTimeout(fn, 600);
  };
  const saveDevice = (next: { sound?: boolean; volume?: number; motion?: 'full' | 'kam' }) => {
    const payload = { sound, volume, motion, ...next };
    void AsyncStorage.multiSet([
      ['m7.sound_volume', String(payload.volume)],
      ['m7.motion', payload.motion],
    ]).catch(() => undefined);
    if (!isOwner) return;
    debounced('device', () => {
      void run('sound', async () => {
        await apiRequest('/settings/device', { method: 'POST', body: payload });
      });
    });
  };

  const scrollRef = useRef<{ scrollTo: (o: { y: number; animated?: boolean }) => void } | null>(null);
  const sectionY = useRef<Record<string, number>>({});
  // Upar wale jump chips ke section, isi kram me.
  const NAV_IDS = ['sec-profile', 'wa-connect', 'google-connect', 'sec-hours', 'sec-ai', 'staff'];
  const [activeNav, setActiveNav] = useState('sec-profile');
  // Anchor section ke BAHARI wrapper (FxSlide) par lagta hai.
  // Pehle andar wale View par tha — uska layout.y parent ke
  // hisaab se ~0 aata tha, isliye har chip top par bhej raha
  // tha aur Prakash ko chips band lage (22:09 IST).
  const anchor = (id: string) => ({
    onLayout: (e: { nativeEvent: { layout: { y: number } } }) => {
      sectionY.current[id] = e.nativeEvent.layout.y;
    },
  });
  const jump = (id: string) => {
    const y = sectionY.current[id];
    if (y === undefined) return;
    setActiveNav(id);
    scrollRef.current?.scrollTo({ y: Math.max(0, y - 8), animated: true });
  };
  // Haath se scroll karne par bhi sahi chip active dikhe.
  const onScrollNav = (e: { nativeEvent: { contentOffset: { y: number } } }) => {
    const y = e.nativeEvent.contentOffset.y + 90;
    let current = NAV_IDS[0];
    for (const id of NAV_IDS) {
      const sy = sectionY.current[id];
      if (sy !== undefined && sy <= y) current = id;
    }
    setActiveNav((prev) => (prev === current ? prev : current));
  };

  const waStateRaw = str(whatsapp, 'state', 'status').toLowerCase();
  const waConnected = bool(whatsapp, 'connected', 'is_connected') ?? waStateRaw === 'connected';
  const waPartial = !waConnected && (waStateRaw === 'partial' || !!str(whatsapp, 'number_masked', 'masked_number', 'phone_number_id_masked'));
  const waMasked = str(whatsapp, 'number_masked', 'masked_number', 'phone_number_id_masked', 'number');
  const waWindowOpen = bool(whatsapp, 'window_open', 'is_window_open');
  const failedJobs = num(whatsapp, 'failed_jobs', 'failed_messages') ?? num(data, 'failed_jobs');
  const google = obj(data.google);
  const googleConfigured = bool(google, 'configured') ?? false;
  const googleSheetOn = bool(google, 'sheet_enabled') ?? false;
  const googleCalendarOn = bool(google, 'calendar_enabled') ?? false;
  const googleEmail = str(google, 'email');
  const googleReconnect = bool(google, 'needs_reconnect') ?? false;
  const googleFailed = num(google, 'failed_syncs');
  const googlePending = num(google, 'pending_syncs');
  const sessionLogoUrl =
    state.status === 'signedIn' ? state.business?.logo_url ?? '' : '';
  const logoUrl =
    localLogoUrl ?? (str(profile, 'logo_url') || sessionLogoUrl);
  const weeklyClosed = str(data, 'weekly_closed_label') || hours.filter((h) => h.closed).map((h) => h.label).join(', ');
  // Audit-2 reassign picker: sirf doosre CHALU staff — band staff
  // ko booking nahi jayegi (backend bhi active hi maangta hai).
  const reassignCandidates = staffBookings
    ? staff.filter((x) => x.active && x.id !== staffBookings.staffId)
    : [];
  const reassignCanConfirm = !!staffBookings
    && !staffBookings.busy
    && (reassignCandidates.length === 0 || staffBookings.picked);

  const saveBtn = (
    key: string,
    label: string,
    variant: FxButtonVariant,
    onPress: () => void,
    disabled = false,
  ) => (
    <FxButton
      variant={variant}
      state={btnState[key] ?? 'idle'}
      disabled={disabled}
      onPress={onPress}
      accessibilityLabel={label}
      outerStyle={styles.saveOuter}
      style={styles.primaryBtn}
      background={<Gradient colors={disabled ? ['#B9CBDC', '#9FB6CC'] : GRADIENTS.primary} style={styles.btnBg} />} // disabled: grey gradient, opacity nahi
      busyContent={<Text style={styles.primaryText}>{t('common.loading')}</Text>}
      successContent={<Text style={styles.successText}>✓ {s('saved')}</Text>}
    >
      <Text style={styles.primaryText}>{label}</Text>
    </FxButton>
  );
  // Important shabd/number bold (point 4): template ke {x} hisse
  // ko bold karke baaki text jaisa hai waisa.
  const boldPart = (template: string, token: string, value: string) => {
    const [before, after] = template.split(token);
    return (
      <>
        {before}
        <Text style={styles.boldInk}>{value}</Text>
        {after ?? ''}
      </>
    );
  };
  const errLine = (key: string) =>
    errors[key] ? (
      <Text style={styles.errorText} accessibilityLiveRegion="polite">{errors[key]}</Text>
    ) : null;
  const ownerNote = !isOwner ? <NoteLine icon="lock-closed-outline" text={s('owner_only')} /> : null;

  // Google row (Prakash 28 Dec): status title ke neeche dot ke saath,
  // Connect/Disconnect/Reconnect button row ke right side — neeche
  // bade button nahi. Handler wahi purane connectGoogle/disconnectGoogle.
  const googleRow = (service: 'sheet' | 'calendar', on: boolean, borderTop: boolean) => {
    const title = s(service === 'sheet' ? 'settings.google_sheet' : 'settings.google_calendar');
    const busyKey = on && !googleReconnect ? `google-off-${service}` : `google-${service}`;
    const busy = btnState[busyKey] === 'busy';
    // Status pill (Prakash 28 Dec): purane right-side badge jaisa —
    // halka rang-bhara pill, dot, small akshar. Not connected = red,
    // Connected = green, Reconnect = amber (app ke status chip rang).
    const pill = googleReconnect
      ? { bg: colors.warnBg, fg: colors.warn, dot: '#D97706' }
      : on
        ? { bg: colors.okBg, fg: colors.ok, dot: '#16A34A' }
        : { bg: colors.badBg, fg: colors.bad, dot: '#DC2626' };
    const statusText = googleReconnect
      ? s('settings.google_reconnect_status')
      : on
        ? s('settings.google_connected')
        : s('settings.google_not_connected');
    const btnLabel = googleReconnect
      ? s('settings.google_reconnect_btn')
      : on
        ? s('settings.google_disconnect')
        : s('settings.google_connect');
    const btnA11y = googleReconnect
      ? `${s('settings.google_reconnect_btn')} ${title}`
      : on
        ? `${s('settings.google_disconnect')} ${title}`
        : s(service === 'sheet' ? 'settings.google_connect_sheet' : 'settings.google_connect_calendar');
    return (
      <View style={[styles.row, borderTop && styles.rowBorderTop]}>
        <View style={styles.iconBox}>
          <Ionicons name={service === 'sheet' ? 'logo-google' : 'calendar-outline'} size={19} color={colors.accentDeep} />
        </View>
        <View style={[styles.main, styles.googleMain]}>
          <Text style={styles.rowTitle} numberOfLines={1}>{title}</Text>
          <View style={[styles.googlePill, { backgroundColor: pill.bg }]}>
            <View style={[styles.googleDot, { backgroundColor: pill.dot }]} />
            <Text style={[styles.googlePillText, { color: pill.fg }]} numberOfLines={1} ellipsizeMode="tail">
              {statusText}
              {on && googleEmail ? ` · ${googleEmail}` : ''}
            </Text>
          </View>
        </View>
        {isOwner ? (
          <Pressable
            onPress={() => (on && !googleReconnect ? disconnectGoogle(service) : connectGoogle(service))}
            disabled={busy}
            accessibilityRole="button"
            accessibilityLabel={btnA11y}
            accessibilityState={{ disabled: busy, busy }}
            hitSlop={6}
            style={({ pressed }) => [
              styles.googleBtn,
              on && !googleReconnect && styles.googleBtnDanger,
              googleReconnect && styles.googleBtnWarn,
              pressed && !busy && styles.googleBtnPressed,
              busy && styles.googleBtnBusy,
            ]}
          >
            {on && !googleReconnect ? null : (
              <Gradient
                colors={googleReconnect ? ['#D97706', '#B45309'] : GRADIENTS.primary}
                style={styles.googleBtnBg}
              />
            )}
            {busy ? (
              <ActivityIndicator size="small" color={on && !googleReconnect ? '#DC2626' : '#fff'} />
            ) : (
              <View style={styles.googleBtnInner}>
                <Ionicons
                  name={googleReconnect ? 'refresh-outline' : on ? 'unlink-outline' : 'link-outline'}
                  size={16}
                  color={on && !googleReconnect ? '#DC2626' : '#fff'}
                />
                <Text
                  style={[styles.googleBtnText, on && !googleReconnect && styles.googleBtnTextDanger]}
                  numberOfLines={1}
                >
                  {btnLabel}
                </Text>
              </View>
            )}
          </Pressable>
        ) : null}
      </View>
    );
  };

  const toggleRow = (
    icon: keyof typeof Ionicons.glyphMap,
    title: string,
    sub: string,
    value: boolean,
    onChange: ((v: boolean) => void) | null,
  ) => (
    <View style={styles.row}>
      <View style={styles.iconBox}><Ionicons name={icon} size={19} color={colors.accentDeep} /></View>
      <View style={styles.main}>
        <Text style={styles.rowTitle}>{title}</Text>
        <Text style={styles.rowSub}>{sub}</Text>
      </View>
      {onChange && isOwner ? (
        <Switch
          value={value}
          onValueChange={onChange}
          trackColor={{ false: '#D4D4D8', true: colors.brand }}
          thumbColor="#fff"
          accessibilityLabel={title}
        />
      ) : (
        <Badge kind={value ? 'ok' : 'cold'} label={s(value ? 'on' : 'off')} />
      )}
    </View>
  );

  const chips = <T extends string>(
    options: { value: T; label: string }[],
    value: T,
    onPick: (v: T) => void,
    disabled = false,
    oneLine = false,
  ) => (
    <View style={oneLine ? styles.chipRowOneLine : styles.chipRow}>
      {options.map((o) => {
        const active = o.value === value;
        return (
          <Pressable
            key={o.value || 'unset'}
            disabled={disabled}
            onPress={() => onPick(o.value)}
            accessibilityRole="button"
            accessibilityLabel={o.label}
            accessibilityState={{ selected: active, disabled }}
            hitSlop={6}
            style={({ pressed }) => [oneLine && styles.chipFlex, pressed && !disabled && styles.chipPressed]}
          >
            {active ? (
              <Gradient colors={GRADIENTS.chip} style={[styles.chipActive, oneLine && styles.chipSmall]}>
                <Text style={[styles.chipTextActive, oneLine && styles.chipTextSmall]} numberOfLines={1}>{o.label}</Text>
              </Gradient>
            ) : (
              <View style={[styles.chip, oneLine && styles.chipSmall, disabled && styles.chipDisabled]}>
                <Text style={[styles.chipText, oneLine && styles.chipTextSmall]} numberOfLines={1}>{o.label}</Text>
              </View>
            )}
          </Pressable>
        );
      })}
    </View>
  );

  const field = (
    label: string,
    value: string,
    onChange: (v: string) => void,
    opts: { placeholder?: string; secure?: boolean; keyboard?: 'default' | 'phone-pad' | 'numeric'; maxLength?: number; editable?: boolean } = {},
  ) => (
    <View style={styles.fieldWrap}>
      <Text style={styles.fieldLabel}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholder={opts.placeholder}
        placeholderTextColor={colors.faint}
        secureTextEntry={opts.secure}
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType={opts.keyboard ?? 'default'}
        maxLength={opts.maxLength}
        editable={opts.editable ?? true}
        accessibilityLabel={label}
        style={[styles.input, (opts.editable ?? true) === false && styles.inputDisabled]}
      />
    </View>
  );

  const section = (id: string, title: string, sub: string | undefined, index: number, children: ReactNode) => (
    <FxSlide key={id} index={index} {...anchor(id)}>
      <View>
        <View style={styles.secHead}>
          <Text style={styles.secTitle}>{title}</Text>
          {sub ? <Text style={styles.secSub}>{sub}</Text> : null}
        </View>
        <View style={styles.card}>{children}</View>
      </View>
    </FxSlide>
  );

  // Picker ke liye: khaali list = sab tick dikhenge. Ek bachi
  // service band nahi hogi — khaali list server par "sab"
  // ban jati, isliye aakhri tick hatana roka hai.
  const effectiveSvcIds = (ids: string[]) =>
    ids.length === 0
      ? servicesAll.map((x) => x.id)
      : ids.filter((id) => servicesAll.some((x) => x.id === id));
  const toggleSvc = (staffId: string, svcId: string) => {
    const st = staff.find((x) => x.id === staffId);
    if (!st) return;
    const cur = staffEdits[staffId] ?? { breakStart: st.breakStart, breakEnd: st.breakEnd, serviceIds: st.serviceIds };
    const eff = effectiveSvcIds(cur.serviceIds);
    if (eff.includes(svcId) && eff.length <= 1) return;
    const next = eff.includes(svcId)
      ? eff.filter((x) => x !== svcId)
      : [...eff, svcId];
    setStaffEdits((m) => ({ ...m, [staffId]: { ...cur, serviceIds: next } }));
  };
  const sheetStaff = svcSheetStaffId
    ? staff.find((x) => x.id === svcSheetStaffId) ?? null
    : null;
  const sheetEdit = sheetStaff
    ? staffEdits[sheetStaff.id] ?? { breakStart: sheetStaff.breakStart, breakEnd: sheetStaff.breakEnd, serviceIds: sheetStaff.serviceIds }
    : null;
  const sheetSelected = sheetEdit ? effectiveSvcIds(sheetEdit.serviceIds) : [];
  const sheetRows = servicesAll.filter((x) =>
    x.name.toLowerCase().includes(svcSearch.trim().toLowerCase()));

  // Team login: Settings me sirf apna password. Business profile,
  // logo, WhatsApp, Google, hours, AI, staff, team login, setup —
  // kuch nahi dikhega. Bhasha/sound More me hai, logout yahan bhi.
  if (!isOwner) {
    return (
      <View style={styles.root}>
        <ScrollView
          contentContainerStyle={styles.content}
          removeClippedSubviews
          keyboardShouldPersistTaps="handled"
        >
          {onBack ? (
            <Pressable onPress={onBack} accessibilityRole="button" accessibilityLabel={s('back')} hitSlop={6} style={styles.backBtn}>
              <Ionicons name="chevron-back" size={20} color={colors.brandDeep} />
              <Text style={styles.backText}>{s('back')}</Text>
            </Pressable>
          ) : null}
          <PageTitle title={t('nav.settings')} sub={t('team.settings_note')} />
          {section('sec-password', s('settings.change_password_btn'), s('settings.own_password'), 0, (
            <View style={styles.formBlock}>
              {field(s('settings.old_password'), curPw, setCurPw, { secure: true, placeholder: s('settings.old_password_ph') })}
              {field(s('settings.new_password'), newPw, setNewPw, { secure: true, placeholder: s('settings.new_password_ph') })}
              {field(s('settings.new_password2'), newPw2, setNewPw2, { secure: true, placeholder: s('settings.new_password2_ph') })}
              {errLine('password')}
              {saveBtn('password', s('settings.change_password_btn'), 'confirm', () => {
                if (!curPw) return fail('password', s('required'));
                if (newPw.length < 8) return fail('password', s('pw_short'));
                if (newPw !== newPw2) return fail('password', s('pw_mismatch'));
                void run('password', async () => {
                  await apiRequest('/settings/password', {
                    method: 'POST',
                    body: { current_password: curPw, new_password: newPw, new_password2: newPw2 },
                  });
                  setCurPw('');
                  setNewPw('');
                  setNewPw2('');
                });
              })}
              <Text style={styles.rowSub}>{s('settings.password_note')}</Text>
              {sessionWarning ? (
                <NoteLine icon="phone-portrait-outline" text={sessionWarning} />
              ) : null}
            </View>
          ))}
          {onLogout ? (
            <Pressable onPress={onLogout} accessibilityRole="button" accessibilityLabel={t('more.logout')} hitSlop={6} style={styles.logoutBtn}>
              <Text style={styles.logoutText}>{t('more.logout')}</Text>
            </Pressable>
          ) : null}
        </ScrollView>
      </View>
    );
  }

  let idx = 0;
  return (
    <View style={styles.root}>
      <ScrollView
        ref={(r) => { scrollRef.current = r as typeof scrollRef.current; }}
        contentContainerStyle={styles.content}
        onScroll={onScrollNav}
        scrollEventThrottle={64}
        removeClippedSubviews
        keyboardShouldPersistTaps="handled"
        refreshControl={
          <RefreshControl refreshing={q.isRefetching} onRefresh={() => void q.refetch()} colors={[colors.brand]} tintColor={colors.brand} />
        }
      >
        {onBack ? (
          <Pressable onPress={onBack} accessibilityRole="button" accessibilityLabel={s('back')} hitSlop={6} style={styles.backBtn}>
            <Ionicons name="chevron-back" size={20} color={colors.brandDeep} />
            <Text style={styles.backText}>{s('back')}</Text>
          </Pressable>
        ) : null}
        <PageTitle
          title={t('nav.settings')}
          sub={s('settings.sub_preview', { type: bizType.charAt(0).toUpperCase() + bizType.slice(1) })}
        />
        {!isOwner ? <NoteLine icon="lock-closed-outline" text={s('settings.staff_note')} /> : null}
        {q.data && q.isError ? (
          <NoteLine icon="cloud-offline-outline" text={t('audit.offline')} />
        ) : q.data && q.dataUpdatedAt && Date.now() - q.dataUpdatedAt > 180000 ? (
          <NoteLine icon="time-outline" text={t('audit.stale')} />
        ) : null}
        {!q.data && q.isPending ? <LoadingCard /> : null}
        {!q.data && q.isError ? (
          <ErrorCard
            onRetry={() => void q.refetch()}
            message={friendlyError(q.error, t, lang)}
          />
        ) : null}

        {q.data ? (
          <>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.navChips}>
              {[
                ['sec-profile', s('settings.business_profile')],
                ['wa-connect', s('settings.wa_connection')],
                ['google-connect', s('settings.google_section')],
                ['sec-hours', s('settings.working_hours')],
                ['sec-ai', s('settings.ai_section')],
                ['staff', s('settings.staff_title')],
              ].map(([id, label]) => {
                const active = activeNav === id;
                return (
                  <Pressable
                    key={id}
                    onPress={() => jump(id)}
                    accessibilityRole="button"
                    accessibilityLabel={label}
                    accessibilityState={{ selected: active }}
                    hitSlop={6}
                    style={({ pressed }) => [styles.navChip, active && styles.navChipActive, pressed && styles.chipPressed]}
                  >
                    <Text style={[styles.navChipText, active && styles.navChipTextActive]}>{label}</Text>
                  </Pressable>
                );
              })}
            </ScrollView>

            {section('sec-profile', s('settings.business_profile'), undefined, idx++, (
              <>
                <View style={styles.row}>
                  <Pressable
                    onPress={isOwner ? () => void pickLogo() : undefined}
                    disabled={!isOwner}
                    accessibilityRole="button"
                    accessibilityLabel={s(logoUrl ? 'settings.logo_change' : 'settings.logo_add')}
                    hitSlop={6}
                    style={styles.logoWrap}
                  >
                    <BusinessLogo logoUrl={logoUrl} name={pName || bizType} size={52} />
                    {isOwner ? (
                      <View style={styles.logoBadge}>
                        <Ionicons name="camera" size={12} color="#fff" />
                      </View>
                    ) : null}
                  </Pressable>
                  <View style={styles.main}>
                    <Text style={styles.profileName}>{pName || '—'}</Text>
                    <Text style={styles.rowSub}>{bizType.charAt(0).toUpperCase() + bizType.slice(1)}{pPhone ? ` · ${pPhone}` : ''}</Text>
                    <Text style={styles.rowSub}>{pAddress ? `${pAddress} · ` : ''}{s('settings.customer_sees_name')}</Text>
                  </View>
                  {isOwner ? (
                    <Pressable onPress={() => setProfileEdit((v) => !v)} accessibilityRole="button" accessibilityLabel={s('edit')} accessibilityState={{ expanded: profileEdit }} hitSlop={6} style={styles.editBtn}>
                      <Text style={styles.editText}>{s('edit')}</Text>
                    </Pressable>
                  ) : null}
                </View>
                {isOwner && profileEdit ? (
                  <View style={styles.formBlock}>
                    {field(s('biz_name'), pName, setPName, { maxLength: 120 })}
                    {field(s('phone'), pPhone, setPPhone, { placeholder: s('phone_ph'), keyboard: 'phone-pad', maxLength: 30 })}
                    {field(s('address'), pAddress, setPAddress, { placeholder: s('address_ph'), maxLength: 300 })}
                    <Text style={styles.rowSub}>
                      <Text style={styles.boldInk}>1 MB</Text>
                      {` · ${s('settings.logo_hint')} ${s('settings.logo_crop_hint')}`}
                    </Text>
                    <View style={styles.chipRow}>
                      <Pressable
                        onPress={() => void pickLogo()}
                        accessibilityRole="button"
                        accessibilityLabel={s(logoUrl ? 'settings.logo_change' : 'settings.logo_add')}
                        hitSlop={6}
                        style={styles.logoBtn}
                      >
                        <Ionicons name="image-outline" size={17} color={colors.brandDeep} />
                        <Text style={styles.editText}>{s(logoUrl ? 'settings.logo_change' : 'settings.logo_add')}</Text>
                      </Pressable>
                      {logoUrl ? (
                        <Pressable
                          onPress={removeLogo}
                          accessibilityRole="button"
                          accessibilityLabel={s('settings.logo_remove')}
                          hitSlop={6}
                          style={styles.logoRemoveBtn}
                        >
                          <Ionicons name="trash-outline" size={16} color="#DC2626" />
                          <Text style={styles.logoRemoveText}>{s('settings.logo_remove')}</Text>
                        </Pressable>
                      ) : null}
                    </View>
                    {errLine('logo')}
                    {errLine('logo-remove')}
                  </View>
                ) : null}
                <View style={styles.typeBlock}>
                  <Text style={styles.rowTitle}>{s('settings.business_type')}</Text>
                  <Text style={styles.rowSub}>{s('settings.business_type_sub')}</Text>
                  {chips(
                    ['salon', 'kirana', 'clinic', 'coaching'].map((v) => ({ value: v, label: v.charAt(0).toUpperCase() + v.slice(1) })),
                    pType,
                    (v) => {
                      const prev = pType;
                      setPType(v);
                      if (v !== prev) saveChip({ biz_type: v }, () => setPType(prev));
                    },
                    !isOwner,
                  )}
                </View>
                <View style={styles.typeBlock}>
                  <Text style={styles.rowTitle}>{s('settings.audience')}</Text>
                  <Text style={styles.rowSub}>{s('settings.audience_sub')}</Text>
                  <AudienceChips labels={{ mens: s('settings.audience_mens'), womens: s('settings.audience_womens'), both: s('settings.audience_both'), unset: s('settings.audience_unset') }} value={audience} disabled={!isOwner} onPick={(v) => { const prev = audience; setAudience(v); if (v !== prev) saveChip({ audience: v }, () => setAudience(prev)); }} />
                </View>
                {errLine('profile')}
                {isOwner && profileEdit
                  ? saveBtn('profile', s('settings.save_changes'), 'confirm', () => {
                      if (!pName.trim()) return fail('profile', s('required'));
                      void run('profile', async () => {
                        await apiRequest('/settings/profile', {
                          method: 'POST',
                          body: { name: pName.trim(), phone: pPhone.trim(), address: pAddress.trim() },
                        });
                      });
                    })
                  : null}
                {!isOwner ? ownerNote : null}
              </>
            ))}

            {section('wa-connect', s('settings.wa_connection'), undefined, idx++, (
              <>
                <View style={styles.row}>
                  <View style={[styles.iconBox, styles.waIcon]}><Ionicons name="logo-whatsapp" size={20} color="#075E54" /></View>
                  <View style={styles.main}>
                    <View style={styles.waTitleRow}>
                      <View style={[styles.waDot, { backgroundColor: waConnected ? '#16A34A' : waPartial ? '#D97706' : '#94A3B8' }]} />
                      <Text style={styles.waTitle}>
                        {waConnected ? s('settings.wa_connected_title') : waPartial ? s('settings.wa_partial_title') : s('settings.wa_not_connected')}
                      </Text>
                    </View>
                    {waMasked ? (
                      <Text style={styles.rowSub}>
                        Number ID <Text style={styles.boldInk}>{waMasked}</Text>
                        {' · '}24h window:{' '}
                        <Text style={styles.boldInk}>{s(waWindowOpen ? 'settings.wa_open' : 'settings.wa_closed')}</Text>
                      </Text>
                    ) : null}
                    {str(whatsapp, 'last_message_label') ? (
                      <Text style={styles.rowSub}>
                        {boldPart(s('settings.wa_last_msg_line'), '{when}', str(whatsapp, 'last_message_label'))}
                        {waWindowOpen && str(whatsapp, 'window_closes_label') ? (
                          <>
                            {' · '}
                            {boldPart(s('settings.wa_window_until'), '{when}', str(whatsapp, 'window_closes_label'))}
                          </>
                        ) : !waWindowOpen ? (
                          <>{' · '}{s('settings.wa_template_needed')}</>
                        ) : null}
                      </Text>
                    ) : null}
                    {waPartial ? <Text style={styles.rowSub}>{s('settings.wa_partial_sub')}</Text> : null}
                  </View>
                  <Badge
                    kind={waConnected ? 'ok' : waPartial ? 'warm' : 'cold'}
                    label={waConnected ? s('settings.wa_live') : waPartial ? s('settings.wa_partial') : s('settings.wa_not_connected_badge')}
                  />
                </View>
                <View style={[styles.row, styles.rowBorderTop]}>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.failed_msgs')}</Text>
                    <Text style={styles.rowSub}>
                      {failedJobs === null
                        ? t('audit.unknown')
                        : failedJobs
                          ? boldPart(s('settings.failed_some'), '{n}', String(failedJobs))
                          : s('settings.failed_none')}
                    </Text>
                  </View>
                  <Badge kind={failedJobs ? 'bad' : 'ok'} label={failedJobs === null ? '—' : `${failedJobs} ${s('fail_word')}`} />
                </View>
                {isOwner ? (
                  <View style={[styles.formBlock, styles.rowBorderTop]}>
                    <View style={styles.waBtnRow}>
                      <Pressable
                        onPress={() => setWaChangeOpen((v) => !v)}
                        accessibilityRole="button"
                        accessibilityLabel={waMasked ? s('change_number') : s('connect_number')}
                        accessibilityState={{ expanded: waChangeOpen }}
                        hitSlop={6}
                        style={styles.waBtn}
                      >
                        <Text style={styles.waBtnText}>{waMasked ? s('change_number') : s('connect_number')}</Text>
                      </Pressable>
                      {waMasked ? (
                        <Pressable
                          onPress={() =>
                            setConfirm({
                              message: s('wa_remove_confirm'),
                              danger: true,
                              run: async () => {
                                await run('wa-remove', async () => {
                                  await apiRequest('/settings/whatsapp-disconnect', { method: 'POST', body: {} });
                                });
                              },
                            })
                          }
                          accessibilityRole="button"
                          accessibilityLabel={s('settings.remove')}
                          hitSlop={6}
                          style={styles.waBtn}
                        >
                          <Text style={styles.waBtnText}>{s('settings.remove')}</Text>
                        </Pressable>
                      ) : null}
                    </View>
                    {waChangeOpen ? (
                      <>
                        {field(s('number_id_label'), waNumberId, setWaNumberId, {
                          placeholder: s('number_id_ph'),
                          keyboard: 'numeric',
                          maxLength: 20,
                        })}
                        <Text style={styles.rowSub}>{s('settings.wa_connect_guide')}</Text>
                        {waClaimCode ? (
                          <Text style={styles.rowSub}>
                            Proof code: <Text style={styles.boldInk}>{waClaimCode}</Text>
                            {waClaimMsg ? `\n${waClaimMsg}` : ''}
                          </Text>
                        ) : waClaimMsg ? (
                          <Text style={styles.rowSub}>{waClaimMsg}</Text>
                        ) : null}
                        {errLine('wa-connect')}
                        {saveBtn('wa-connect', waMasked ? s('change_number') : s('connect_number'), 'confirm', () => {
                          const id = waNumberId.trim();
                          if (!/^\d{8,20}$/.test(id)) return fail('wa-connect', s('number_id_ph'));
                          void run('wa-connect', async () => {
                            const res = await apiRequest<Record<string, unknown>>('/settings/whatsapp-connect', {
                              method: 'POST',
                              body: { wa_phone_number_id: id },
                            });
                            const code = typeof res?.wa_claim_code === 'string' ? res.wa_claim_code : '';
                            const msg = typeof res?.message === 'string' ? res.message : '';
                            setWaClaimCode(code);
                            setWaClaimMsg(msg);
                            setWaNumberId('');
                            if (!code) setWaChangeOpen(false);
                          });
                        })}
                      </>
                    ) : null}
                    {errLine('wa-remove')}
                  </View>
                ) : (
                  ownerNote
                )}
              </>
            ))}

            {section('google-connect', s('settings.google_section'), s('settings.google_sub'), idx++, (
              <>
                {googleReconnect ? (
                  <View style={styles.row}>
                    <View style={styles.main}>
                      <Text style={styles.rowTitle}>{s('settings.google_reconnect')}</Text>
                    </View>
                    <Badge kind="bad" label="!" />
                  </View>
                ) : null}
                {googleFailed !== null && googleFailed > 0 ? (
                  <View style={[styles.row, googleReconnect && styles.rowBorderTop]}>
                    <View style={styles.main}>
                      <Text style={styles.rowSub}>
                        {boldPart(s('settings.google_failed'), '{n}', String(googleFailed))}
                      </Text>
                    </View>
                    <Badge kind="warm" label={String(googleFailed)} />
                  </View>
                ) : null}
                {googlePending !== null && googlePending > 0 ? (
                  <View style={[styles.row, (googleReconnect || (googleFailed ?? 0) > 0) && styles.rowBorderTop]}>
                    <View style={styles.main}>
                      <Text style={styles.rowSub}>
                        {boldPart(s('settings.google_pending'), '{n}', String(googlePending))}
                      </Text>
                    </View>
                    <Badge kind="warm" label={String(googlePending)} />
                  </View>
                ) : null}
                {googleRow('sheet', googleSheetOn, googleReconnect || (googleFailed ?? 0) > 0 || (googlePending ?? 0) > 0)}
                {googleRow('calendar', googleCalendarOn, true)}
                {isOwner ? (
                  <>
                    {!googleConfigured ? (
                      <View style={[styles.formBlock, styles.rowBorderTop]}>
                        <Text style={styles.rowSub}>{s('settings.google_setup_pending')}</Text>
                      </View>
                    ) : null}
                    {errLine('google')}
                  </>
                ) : (
                  ownerNote
                )}
              </>
            ))}

            {section('sec-hours', s('settings.working_hours'), s('settings.working_hours_sub', { type: bizType.charAt(0).toUpperCase() + bizType.slice(1) }), idx++, (
              <>
                {hours.map((h, i) => (
                  <View key={h.key} style={[styles.hoursRow, i > 0 && styles.rowBorderTop]}>
                    {/* Do-line row (Prakash 27 Dec raat): pehle ek
                        line me din + do time + Open + toggle ghusa
                        tha, time kat raha tha aur Open clock icon
                        par overlap tha. Ab upar din + state chip +
                        toggle, neeche poori chaudaai me dono time. */}
                    <View style={styles.hoursTop}>
                      <Text style={[styles.dayLabel, h.closed && styles.dayLabelOff]} numberOfLines={1}>
                        {h.label}
                      </Text>
                      {h.half && !h.closed ? <Text style={styles.halfChip}>{s('settings.half_day')}</Text> : null}
                      <View style={[styles.stateChip, h.closed ? styles.stateChipClosed : styles.stateChipOpen]}>
                        <View style={[styles.stateDot, h.closed ? styles.stateDotClosed : styles.stateDotOpen]} />
                        <Text style={[styles.stateChipText, h.closed ? styles.stateTextClosed : styles.stateTextOpen]}>
                          {s(h.closed ? 'settings.closed_day' : 'settings.open_day')}
                        </Text>
                      </View>
                      {isOwner ? (
                        <Switch
                          value={!h.closed}
                          onValueChange={(v) => setHours((rows) => rows.map((r) => (r.key === h.key ? { ...r, closed: !v } : r)))}
                          trackColor={{ false: colors.switchOff, true: colors.brand }}
                          thumbColor="#fff"
                          accessibilityLabel={`${h.label} ${s(h.closed ? 'settings.closed_day' : 'settings.open_day')}`}
                        />
                      ) : null}
                    </View>
                    {isOwner ? (
                      <View style={styles.hoursInputs}>
                        <View style={styles.hoursField}>
                          <DateTimeField
                            mode="time"
                            value={parseTimeHHMM(h.open)}
                            placeholder={s('choose_time')}
                            disabled={h.closed}
                            onChange={(d) =>
                              setHours((rows) => rows.map((r) => (r.key === h.key ? { ...r, open: formatTimeHHMM(d) } : r)))
                            }
                          />
                        </View>
                        <Text style={styles.hoursDash}>–</Text>
                        <View style={styles.hoursField}>
                          <DateTimeField
                            mode="time"
                            value={parseTimeHHMM(h.close)}
                            placeholder={s('choose_time')}
                            disabled={h.closed}
                            onChange={(d) =>
                              setHours((rows) => rows.map((r) => (r.key === h.key ? { ...r, close: formatTimeHHMM(d) } : r)))
                            }
                          />
                        </View>
                      </View>
                    ) : !h.closed ? (
                      <Text style={styles.rowSub}>
                        {`${h.open} – ${h.close}${h.half ? ` (${s('settings.half_day').toLowerCase()})` : ''}`}
                      </Text>
                    ) : null}
                  </View>
                ))}
                {errLine('hours')}
                {isOwner
                  ? saveBtn('hours', s('settings.save_changes'), 'morph', () => {
                      if (hours.some((h) => !h.closed && (!TIME_RE.test(h.open) || !TIME_RE.test(h.close)))) {
                        return fail('hours', s('bad_time'));
                      }
                      if (hours.some((h) => !h.closed && h.open >= h.close)) {
                        return fail('hours', s('hours_order'));
                      }
                      void saveHours(false);
                    })
                  : ownerNote}
              </>
            ))}

            {section('sec-ai', s('settings.ai_section'), s('settings.ai_section_sub'), idx++, (
              <>
                {toggleRow('flash-outline', s('settings.ai_on'), s('settings.ai_on_sub'), tg.ai, (v) => {
                  if (!v) {
                    setConfirm({
                      message: s('settings.ai_off_confirm'),
                      run: async () => saveToggle('ai_enabled', 'ai', false),
                    });
                  } else saveToggle('ai_enabled', 'ai', true);
                })}
                <View style={styles.rowBorderTop}>
                  {toggleRow('notifications-outline', s('settings.reminder_title'), s('settings.reminder_sub', { action: ({ salon: 'Booking', clinic: 'Appointment', coaching: 'Admission', kirana: 'Order' } as Record<string, string>)[bizType] ?? 'Booking' }), tg.reminder, (v) => saveToggle('reminder', 'reminder', v))}
                </View>
                <View style={styles.rowBorderTop}>
                  {toggleRow('refresh-outline', s('settings.memory_title'), s('settings.memory_sub'), tg.memory, (v) => saveToggle('memory', 'memory', v))}
                </View>
                {/* Voice feature asal me live hai (STT+TTS, worker
                    jobs.py) — asli toggle, auto-save. Photo
                    samajhna abhi live nahi (sirf caption padhta
                    hai, vision nahi) — fake switch nahi, saaf
                    line hai. Backend truth report me. */}
                <View style={styles.rowBorderTop}>
                  {toggleRow('mic-outline', s('settings.voice_title'), s('voice_sub_live'), tg.voice, (v) => saveToggle('voice', 'voice', v))}
                </View>
                <View style={styles.rowBorderTop}>
                  {toggleRow('image-outline', s('settings.photo_title'), s('photo_sub_honest'), tg.photo, (v) => saveToggle('photo', 'photo', v))}
                </View>
                <View style={[styles.row, styles.rowBorderTop]}>
                  <View style={styles.iconBox}><Ionicons name="pricetag-outline" size={19} color={colors.accentDeep} /></View>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.discount_limit')}</Text>
                    <Text style={styles.rowSub}>{s('settings.discount_limit_sub')}</Text>
                  </View>
                  {isOwner ? (
                    <View style={styles.stepper}>
                      <Pressable disabled={discount === null || discount <= 0} onPress={() => { if (discount === null) return; const v = Math.max(0, discount - 5); setDiscount(v); debounced('discount', () => void run('ai', async () => { await apiRequest('/settings/discount', { method: 'POST', body: { discount_limit_percent: v } }); })); }} accessibilityRole="button" accessibilityLabel="−" accessibilityState={{ disabled: discount === null || discount <= 0 }} hitSlop={6} style={styles.stepBtn}>
                        <Text style={styles.stepText}>−</Text>
                      </Pressable>
                      <Text style={styles.stepVal}>{discount === null ? '—' : `${discount}%`}</Text>
                      <Pressable disabled={discount === null || discount >= 50} onPress={() => { if (discount === null) return; const v = Math.min(50, discount + 5); setDiscount(v); debounced('discount', () => void run('ai', async () => { await apiRequest('/settings/discount', { method: 'POST', body: { discount_limit_percent: v } }); })); }} accessibilityRole="button" accessibilityLabel="+" accessibilityState={{ disabled: discount === null || discount >= 50 }} hitSlop={6} style={styles.stepBtn}>
                        <Text style={styles.stepText}>+</Text>
                      </Pressable>
                    </View>
                  ) : (
                    <Text style={styles.stepVal}>{discount === null ? '—' : `${discount}%`}</Text>
                  )}
                </View>
                <View style={[styles.row, styles.rowBorderTop]}>
                  <View style={styles.iconBox}><Ionicons name="language-outline" size={19} color={colors.accentDeep} /></View>
                  <Text style={[styles.rowSub, styles.main]}>{s('settings.reply_language_note')}</Text>
                </View>
                {errLine('ai')}
                {!isOwner ? ownerNote : null}
              </>
            ))}

            {section('sec-booking', s('settings.booking_section'), s('settings.booking_section_sub'), idx++, (
              <>
                <View style={styles.row}>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.min_lead')}</Text>
                    <Text style={styles.rowSub}>{s('settings.min_lead_sub')}</Text>
                  </View>
                  {isOwner ? (
                    <TextInput value={minLead} onChangeText={setMinLead} keyboardType="numeric" accessibilityLabel={s('settings.min_lead')} style={styles.numInput} />
                  ) : (
                    <Text style={styles.stepVal}>{minLead === '' ? '—' : `${minLead} ${s('minute_word')}`}</Text>
                  )}
                </View>
                <View style={[styles.row, styles.rowBorderTop]}>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.buffer')}</Text>
                    <Text style={styles.rowSub}>{s('settings.buffer_sub')}</Text>
                  </View>
                  {isOwner ? (
                    <TextInput value={bufferMin} onChangeText={setBufferMin} keyboardType="numeric" accessibilityLabel={s('settings.buffer')} style={styles.numInput} />
                  ) : (
                    <Text style={styles.stepVal}>{bufferMin === '' ? '—' : `${bufferMin} ${s('minute_word')}`}</Text>
                  )}
                </View>
                {errLine('booking')}
                {isOwner
                  ? saveBtn('booking', s('settings.save_changes'), 'border', () => {
                      const lead = minLead.trim() === '' ? NaN : Number(minLead);
                      const buf = bufferMin.trim() === '' ? NaN : Number(bufferMin);
                      if (!Number.isFinite(lead) || lead < 0 || lead > 10080 || !Number.isFinite(buf) || buf < 0 || buf > 480) {
                        return fail('booking', s('bad_number'));
                      }
                      void run('booking', async () => {
                        await apiRequest('/settings/booking', {
                          method: 'POST',
                          body: { min_lead_minutes: lead, buffer_min: buf },
                        });
                      });
                    })
                  : ownerNote}
              </>
            ))}

            {section('sec-notif', t('notifications.title'), undefined, idx++, (
              <>
                {toggleRow('checkmark-circle-outline', s('settings.approval_alert'), s('settings.approval_alert_sub'), tg.approval, (v) => saveToggle('approval_alert', 'approval', v))}
                <View style={styles.rowBorderTop}>{toggleRow('people-outline', s('settings.lead_alert'), s('settings.lead_alert_sub'), tg.lead, (v) => saveToggle('lead_alert', 'lead', v))}</View>
                <View style={styles.rowBorderTop}>{toggleRow('chatbubble-outline', s('settings.handoff_alert'), s('settings.handoff_alert_sub'), tg.handoff, (v) => saveToggle('handoff_alert', 'handoff', v))}</View>
                <View style={styles.rowBorderTop}>{toggleRow('sunny-outline', s('settings.morning_report'), s('morning_sub'), tg.morning, (v) => saveToggle('morning_report', 'morning', v))}</View>
                {pushConfigMessage() ? (
                  <NoteLine
                    icon="notifications-off-outline"
                    text={pushConfigMessage() ?? ''}
                  />
                ) : null}
                {errLine('notif')}
                {!isOwner ? ownerNote : null}
              </>
            ))}

            {section('sec-sound', s('settings.sound_motion'), s('settings.admin_only'), idx++, (
              <>
                <View style={styles.row}>
                  <View style={styles.iconBox}><Ionicons name={sound ? 'volume-high-outline' : 'volume-mute-outline'} size={19} color={colors.accentDeep} /></View>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.sound')}</Text>
                    <Text style={styles.rowSub}>{s('settings.sound_sub')}</Text>
                  </View>
                  <Switch
                    value={sound}
                    onValueChange={(v) => {
                      setSound(v);
                      void setSoundOn(v);
                      saveDevice({ sound: v });
                    }}
                    trackColor={{ false: '#D4D4D8', true: colors.brand }}
                    thumbColor="#fff"
                    accessibilityLabel={s('settings.sound')}
                  />
                </View>
                <View style={[styles.row, styles.rowBorderTop]}>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.volume')}</Text>
                    <Text style={styles.rowSub}>{s('settings.volume_sub')}</Text>
                    <View style={styles.volBar}>
                      <View style={[styles.volFill, { width: `${volume}%` }]} />
                    </View>
                  </View>
                  <View style={styles.stepper}>
                    <Pressable onPress={() => { const v = Math.max(0, volume - 10); setVolume(v); void setSoundVolume(v); saveDevice({ volume: v }); }} accessibilityRole="button" accessibilityLabel="−" hitSlop={6} style={styles.stepBtn}>
                      <Text style={styles.stepText}>−</Text>
                    </Pressable>
                    <Text style={styles.stepVal}>{volume}%</Text>
                    <Pressable onPress={() => { const v = Math.min(100, volume + 10); setVolume(v); void setSoundVolume(v); saveDevice({ volume: v }); }} accessibilityRole="button" accessibilityLabel="+" hitSlop={6} style={styles.stepBtn}>
                      <Text style={styles.stepText}>+</Text>
                    </Pressable>
                  </View>
                </View>
                <View style={[styles.formBlock, styles.rowBorderTop]}>
                  <Text style={styles.rowTitle}>{s('settings.sound_test')}</Text>
                  <Text style={styles.rowSub}>{s('settings.sound_test_sub')}</Text>
                  <View style={styles.chipRow}>
                    {([
                      ['booking', 'settings.snd_booking'], ['pop', 'settings.snd_message'],
                      ['success', 'settings.snd_success'], ['approval', 'settings.snd_approval'],
                      ['handoff', 'settings.snd_handoff'], ['error', 'settings.snd_error'],
                      ['order', 'settings.snd_order'], ['report', 'settings.snd_report'],
                    ] as [SoundName, string][]).map(([name, key]) => (
                      <Pressable key={name} onPress={() => void previewSound(name, volume)} accessibilityRole="button" accessibilityLabel={s(key)} hitSlop={6} style={[styles.chip, styles.soundChip]}>
                        <Ionicons name="play-circle-outline" size={17} color={colors.brandDeep} />
                        <Text style={styles.chipText}>{s(key)}</Text>
                      </Pressable>
                    ))}
                  </View>
                </View>
                <View style={[styles.row, styles.rowBorderTop]}>
                  <View style={styles.iconBox}><Ionicons name="list-outline" size={19} color={colors.accentDeep} /></View>
                  <View style={styles.main}>
                    <Text style={styles.rowTitle}>{s('settings.motion')}</Text>
                    <Text style={styles.rowSub}>{s('settings.motion_sub')}</Text>
                  </View>
                  {chips(
                    [
                      { value: 'full' as const, label: s('settings.motion_full') },
                      { value: 'kam' as const, label: s('settings.motion_less') },
                    ],
                    motion,
                    (v) => {
                      setMotion(v);
                      saveDevice({ motion: v });
                    },
                  )}
                </View>
                {errLine('sound')}
              </>
            ))}

            {section('sec-lang', t('settings.ui_language'), s('settings.ui_language_sub'), idx++, (
              <View style={styles.formBlock}>
                <View style={styles.chipRow}>
                  {LANGS.map((o) => {
                    const active = lang === o.value;
                    return (
                      <Pressable
                        key={o.value}
                        onPress={() => {
                          setLang(o.value);
                          void api.setUiLanguage(o.value).catch(() => {
                            showToast(translateIn(o.value, 'audit.err_network'), 'error');
                          });
                          showToast(translateIn(o.value, 'msg.language_changed'));
                        }}
                        accessibilityRole="button"
                        accessibilityLabel={o.label}
                        accessibilityState={{ selected: active }}
                        hitSlop={6}
                      >
                        {active ? (
                          <Gradient colors={GRADIENTS.chip} style={styles.chipActive}><Text style={styles.chipTextActive}>{o.label}</Text></Gradient>
                        ) : (
                          <View style={styles.chip}><Text style={styles.chipText}>{o.label}</Text></View>
                        )}
                      </Pressable>
                    );
                  })}
                </View>
                <Text style={styles.rowSub}>{t('settings.ui_language_note')}</Text>
              </View>
            ))}

            {section('sec-holiday', s('settings.special_holiday'), s('settings.weekly_closed_hint'), idx++, (
              <>
                {closedDays.length ? (
                  closedDays.map((cd, i) => {
                    const d = parseISODate(cd.date);
                    const dayName = d
                      ? ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'][d.getDay()]
                      : '';
                    return (
                      <View key={cd.date} style={[styles.row, i > 0 && styles.rowBorderTop]}>
                        <View style={[styles.iconBox, styles.waIcon]}>
                          <Ionicons name="calendar-outline" size={19} color={colors.accentDeep} />
                        </View>
                        <View style={styles.main}>
                          <Text style={styles.rowTitle}>
                            {cd.label}
                            {dayName ? (
                              <Text style={dayName === 'Sunday' ? styles.sundayBold : styles.boldInk}>
                                {' · '}{dayName}
                              </Text>
                            ) : null}
                          </Text>
                          <Text style={styles.rowSub}>{s('settings.special_holiday_row')}</Text>
                        </View>
                        {isOwner ? (
                          <Pressable
                            onPress={() =>
                              setConfirm({
                                message: s('holiday_remove_confirm', { label: cd.label }),
                                danger: true,
                                run: async () => {
                                  await run(`holiday-${cd.date}`, async () => {
                                    await apiRequest('/settings/closed-dates/remove', {
                                      method: 'POST',
                                      body: { closed_date: cd.date },
                                    });
                                  });
                                },
                              })
                            }
                            accessibilityRole="button"
                            accessibilityLabel={`${s('settings.remove')} ${cd.label}`}
                            hitSlop={6}
                            style={styles.editBtn}
                          >
                            <Text style={styles.editText}>{s('settings.remove')}</Text>
                          </Pressable>
                        ) : null}
                      </View>
                    );
                  })
                ) : (
                  <View style={styles.holidayEmpty}>
                    <Text style={styles.holidayEmptyTitle}>{s('settings.no_special_holiday')}</Text>
                    {weeklyClosed ? (
                      <Text style={styles.holidayEmptySub}>
                        {s('settings.weekly_closed_prefix')}{' '}
                        <Text style={styles.boldInk}>{weeklyClosed}</Text>
                      </Text>
                    ) : null}
                  </View>
                )}
                {isOwner ? (
                  <View style={[styles.formBlock, styles.rowBorderTop, styles.holidayAdd]}>
                    <Text style={styles.rowTitle}>{s('settings.add_special_holiday')}</Text>
                    <DateTimeField
                      mode="date"
                      value={newHoliday}
                      placeholder={s('choose_date')}
                      onChange={setNewHoliday}
                    />
                    <TextInput value={newHolidayLabel} onChangeText={setNewHolidayLabel} placeholder={s('holiday_name_ph')} placeholderTextColor={colors.faint} style={styles.input} />
                    {errLine('holiday')}
                    {saveBtn('holiday', s('settings.add_special_holiday'), 'magnetic', () => {
                      if (!newHoliday) return fail('holiday', s('choose_date'));
                      void addClosedDay(
                        toISODate(newHoliday),
                        newHolidayLabel.trim() || undefined,
                        false,
                      );
                    })}
                  </View>
                ) : (
                  <NoteLine icon="lock-closed-outline" text={s('settings.special_holiday_owner_only')} />
                )}
              </>
            ))}

            <FxSlide index={idx++} {...anchor('staff')}>
              <View>
                <View style={styles.secHead}>
                  <Text style={styles.secTitle}>{s('settings.staff_section')}</Text>
                  <Text style={styles.secSub}>{staff.length} {s('settings.people_suffix')}</Text>
                </View>
                {unmapped.length ? (
                  <NoteLine icon="alert-circle-outline" text={s('settings.all_staff_hint', { names: unmapped.join(', ') })} />
                ) : null}
                {staff.length === 0 ? (
                  <View style={styles.card}><Text style={styles.emptyBig}>{s('settings.no_staff')}</Text></View>
                ) : (
                  staff.map((st) => {
                    const edit = staffEdits[st.id] ?? { breakStart: st.breakStart, breakEnd: st.breakEnd, serviceIds: st.serviceIds };
                    const setEdit = (patch: Partial<typeof edit>) =>
                      setStaffEdits((m) => ({ ...m, [st.id]: { ...edit, ...patch } }));
                    return (
                      <View key={st.id || st.name} style={[styles.card, styles.staffCard, !st.active && styles.rowOff]}>
                        <View style={styles.row}>
                          <Ini name={st.name} />
                          <View style={styles.main}>
                            <Text style={styles.rowTitle}>{st.name}</Text>
                            {st.timing ? <Text style={styles.rowSub}>{st.timing}</Text> : null}
                            {st.breakStart ? <Text style={styles.rowSub}>{s('settings.break_word')} {st.breakStart} – {st.breakEnd}</Text> : null}
                          </View>
                          <Badge kind={st.active ? 'ok' : 'cold'} label={st.stateLabel} />
                        </View>
                        {isOwner && servicesAll.length ? (
                          <View style={[styles.formBlock, styles.rowBorderTop]}>
                            {(() => {
                              const eff = effectiveSvcIds(edit.serviceIds);
                              const names = servicesAll.filter((x) => eff.includes(x.id)).map((x) => x.name);
                              const summary = edit.serviceIds.length === 0
                                ? s('settings.staff_services_all')
                                : names.slice(0, 3).join(', ')
                                  + (names.length > 3
                                    ? ` ${s('settings.staff_services_more', { count: String(names.length - 3) })}`
                                    : '');
                              return (
                                <>
                                  <View style={styles.svcHeadRow}>
                                    <Text style={[styles.rowTitle, styles.svcHeadTitle]}>{s('settings.staff_services_title', { name: st.name })}</Text>
                                    <Text style={styles.svcCount}>{s('settings.staff_services_count', { selected: String(eff.length), total: String(servicesAll.length) })}</Text>
                                  </View>
                                  <Pressable
                                    onPress={() => { setSvcSearch(''); setSvcSheetStaffId(st.id); }}
                                    accessibilityRole="button"
                                    accessibilityLabel={`${s('settings.staff_services_title', { name: st.name })}: ${summary}`}
                                    hitSlop={6}
                                    style={({ pressed }) => [styles.svcSummary, pressed && styles.svcSummaryPressed]}
                                  >
                                    <Ionicons name="checkmark-circle-outline" size={20} color={colors.brand} />
                                    <View style={styles.main}>
                                      <Text style={styles.svcSummaryText} numberOfLines={1}>{summary}</Text>
                                      <Text style={styles.rowSub}>{s('settings.staff_services_tap')}</Text>
                                    </View>
                                    <Ionicons name="chevron-forward" size={18} color={colors.muted} />
                                  </Pressable>
                                  <View style={styles.svcHeadRow}>
                                    <Pressable
                                      onPress={() => setEdit({ serviceIds: servicesAll.map((x) => x.id) })}
                                      accessibilityRole="button"
                                      accessibilityLabel={s('settings.staff_services_select_all')}
                                      hitSlop={8}
                                      style={styles.svcTextBtn}
                                    >
                                      <Text style={styles.editText}>{s('settings.staff_services_select_all')}</Text>
                                    </Pressable>
                                    <Pressable
                                      onPress={() => setEdit({ serviceIds: [] })}
                                      accessibilityRole="button"
                                      accessibilityLabel={s('settings.staff_services_clear')}
                                      hitSlop={8}
                                      style={styles.svcTextBtn}
                                    >
                                      <Text style={styles.svcClearText}>{s('settings.staff_services_clear')}</Text>
                                    </Pressable>
                                  </View>
                                </>
                              );
                            })()}
                            {errLine(`staff-svc-${st.id}`)}
                            {saveBtn(`staff-svc-${st.id}`, s('settings.staff_services_save'), 'tap', () => {
                              void run(`staff-svc-${st.id}`, async () => {
                                await apiRequest(`/settings/staff/${st.id}/services`, {
                                  method: 'POST',
                                  body: { service_ids: edit.serviceIds },
                                });
                              });
                            })}
                          </View>
                        ) : null}
                        {isOwner ? (
                          <View style={[styles.formBlock, styles.rowBorderTop]}>
                            <Text style={styles.rowTitle}>{s('settings.break_title', { name: st.name })}</Text>
                            <View style={styles.twoCol}>
                              <View style={styles.col}>
                                <DateTimeField
                                  mode="time"
                                  label={s('settings.break_start_label')}
                                  value={parseTimeHHMM(edit.breakStart)}
                                  placeholder={s('choose_time')}
                                  onChange={(d) => setEdit({ breakStart: formatTimeHHMM(d) })}
                                />
                              </View>
                              <View style={styles.col}>
                                <DateTimeField
                                  mode="time"
                                  label={s('settings.break_end')}
                                  value={parseTimeHHMM(edit.breakEnd)}
                                  placeholder={s('choose_time')}
                                  onChange={(d) => setEdit({ breakEnd: formatTimeHHMM(d) })}
                                />
                              </View>
                            </View>
                            {edit.breakStart || edit.breakEnd ? (
                              <Pressable
                                onPress={() => setEdit({ breakStart: '', breakEnd: '' })}
                                accessibilityRole="button"
                                accessibilityLabel={s('break_remove')}
                                hitSlop={6}
                                style={styles.editBtn}
                              >
                                <Text style={styles.editText}>{s('break_remove')}</Text>
                              </Pressable>
                            ) : null}
                            <Text style={styles.rowSub}>{s('settings.break_note')}</Text>
                            {errLine(`staff-break-${st.id}`)}
                            {saveBtn(`staff-break-${st.id}`, s('settings.break_save'), 'border', () => {
                              const a = edit.breakStart.trim();
                              const b = edit.breakEnd.trim();
                              if ((a && !TIME_RE.test(a)) || (b && !TIME_RE.test(b)) || (!!a !== !!b)) {
                                return fail(`staff-break-${st.id}`, s('bad_time'));
                              }
                              void saveBreak(st.id, a, b, false);
                            })}
                            <View style={styles.staffDangerRow}>
                            {st.active ? (
                              <Pressable
                                onPress={() =>
                                  setConfirm({
                                    message: s('settings.staff_deactivate_confirm', { name: st.name }),
                                    danger: true,
                                    run: async () => {
                                      await deactivateStaff(st.id, st.name, false, null);
                                    },
                                  })
                                }
                                accessibilityRole="button"
                                accessibilityLabel={`${s('settings.staff_deactivate')} ${st.name}`}
                                hitSlop={8}
                                style={styles.staffDangerBtn}
                              >
                                <Text style={styles.dangerText}>{s('settings.staff_deactivate')}</Text>
                              </Pressable>
                            ) : (
                              <Pressable
                                onPress={() =>
                                  void run(`staff-act-${st.id}`, async () => {
                                    await apiRequest(`/settings/staff/${st.id}/activate`, {
                                      method: 'POST',
                                      body: {},
                                    });
                                  })
                                }
                                accessibilityRole="button"
                                accessibilityLabel={`${s('activate_staff')} ${st.name}`}
                                hitSlop={6}
                                style={styles.activateBtn}
                              >
                                <Text style={styles.activateText}>{s('activate_staff')}</Text>
                              </Pressable>
                            )}
                            <Pressable
                              onPress={() =>
                                setConfirm({
                                  danger: true,
                                  message: st.bookingCount > 0
                                    ? s('settings.staff_delete_history_confirm', { name: st.name, count: String(st.bookingCount) })
                                    : s('settings.staff_delete_confirm', { name: st.name }),
                                  run: async () => {
                                    await run(`staff-delete-${st.id}`, async () => {
                                      await apiRequest(`/settings/staff/${st.id}/delete`, {
                                        method: 'POST',
                                        body: {},
                                      });
                                    });
                                  },
                                })
                              }
                              accessibilityRole="button"
                              accessibilityLabel={`${s('settings.staff_delete')} ${st.name}`}
                              hitSlop={8}
                              style={styles.staffDangerBtn}
                            >
                              <Ionicons name="trash-outline" size={17} color="#DC2626" />
                              <Text style={styles.dangerText}>{s('settings.staff_delete')}</Text>
                            </Pressable>
                            </View>
                            {errLine(`staff-act-${st.id}`)}
                            {errLine(`staff-del-${st.id}`)}
                            {errLine(`staff-delete-${st.id}`)}
                          </View>
                        ) : null}
                      </View>
                    );
                  })
                )}
                {isOwner ? (
                  <View style={[styles.card, styles.formBlock]}>
                    {field(s('settings.add_staff_label'), newStaff, setNewStaff, { placeholder: s('settings.staff_name_ph'), maxLength: 80 })}
                    {errLine('staff-add')}
                    {saveBtn('staff-add', s('add_staff'), 'magnetic', () => {
                      if (!newStaff.trim()) return fail('staff-add', s('required'));
                      void run('staff-add', async () => {
                        await apiRequest('/settings/staff', { method: 'POST', body: { name: newStaff.trim() } });
                        setNewStaff('');
                      });
                    })}
                  </View>
                ) : (
                  <NoteLine icon="lock-closed-outline" text={s('settings.staff_owner_only')} />
                )}
              </View>
            </FxSlide>

            {section('sec-team', s('settings.dashboard_access'), s('settings.team_login'), idx++, (
              <>
                {team.map((acc, i) => {
                  const edit = teamPwEdits[acc.id] ?? { pw: '', pw2: '', open: false };
                  const setEdit = (patch: Partial<typeof edit>) =>
                    setTeamPwEdits((m) => ({ ...m, [acc.id]: { ...edit, ...patch } }));
                  return (
                    <View key={acc.id || acc.username} style={i > 0 ? styles.rowBorderTop : undefined}>
                      <View style={styles.row}>
                        <View style={styles.main}>
                          <Text style={styles.rowTitle}>{acc.username}</Text>
                          <Text style={styles.rowSub}>
                            {acc.roleLabel}
                            {acc.created ? ` · ${s('settings.team_created', { date: acc.created })}` : ''}
                            {acc.isSelf ? ` · ${s('settings.team_you')}` : ''}
                            {` · ${s('settings.team_last_login', { when: acc.lastLogin })}`}
                          </Text>
                        </View>
                        <Badge kind={acc.role === 'owner' ? 'ok' : 'cold'} label={acc.roleLabel} />
                      </View>
                      {isOwner && acc.role === 'staff' ? (
                        <View style={styles.formBlock}>
                          <Pressable
                            onPress={() => setEdit({ open: !edit.open })}
                            accessibilityRole="button"
                            accessibilityLabel={`${acc.username} ${s('settings.change_password_btn')}`}
                            accessibilityState={{ expanded: edit.open }}
                            hitSlop={6}
                            style={styles.editBtn}
                          >
                            <Text style={styles.editText}>{s('settings.change_password_btn')}</Text>
                          </Pressable>
                          {edit.open ? (
                            <>
                              {field(`${acc.username}${s('settings.new_password_suffix')}`, edit.pw, (v) => setEdit({ pw: v }), { secure: true, placeholder: s('password_ph') })}
                              {field(s('password2'), edit.pw2, (v) => setEdit({ pw2: v }), { secure: true, placeholder: s('password2_ph') })}
                              {errLine(`team-pw-${acc.id}`)}
                              {saveBtn(`team-pw-${acc.id}`, s('settings.change_password_btn'), 'confirm', () => {
                                if (edit.pw.length < 8) return fail(`team-pw-${acc.id}`, s('pw_short'));
                                if (edit.pw !== edit.pw2) return fail(`team-pw-${acc.id}`, s('pw_mismatch'));
                                void run(`team-pw-${acc.id}`, async () => {
                                  await apiRequest(`/settings/team-logins/${acc.id}/password`, {
                                    method: 'POST',
                                    body: { password: edit.pw, password2: edit.pw2 },
                                  });
                                  setEdit({ pw: '', pw2: '', open: false });
                                });
                              })}
                            </>
                          ) : null}
                          {errLine(`team-del-${acc.id}`)}
                          <Pressable
                            onPress={() =>
                              setConfirm({
                                message: s('team_remove_confirm', { username: acc.username }),
                                danger: true,
                                run: async () => {
                                  await run(`team-del-${acc.id}`, async () => {
                                    await apiRequest(`/settings/team-logins/${acc.id}/delete`, { method: 'POST', body: {} });
                                  });
                                },
                              })
                            }
                            accessibilityRole="button"
                            accessibilityLabel={`${s('settings.remove_access')} ${acc.username}`}
                            hitSlop={6}
                            style={styles.dangerBtn}
                          >
                            <Text style={styles.dangerText}>{s('settings.remove_access')}</Text>
                          </Pressable>
                        </View>
                      ) : null}
                    </View>
                  );
                })}
                {isOwner ? (
                  <View style={[styles.formBlock, team.length ? styles.rowBorderTop : undefined]}>
                    {field(s('settings.create_team_login'), teamUser, setTeamUser, { placeholder: s('username_ph'), maxLength: 32 })}
                    {field(s('password'), teamPw, setTeamPw, { secure: true, placeholder: s('password_ph') })}
                    {field(s('password2'), teamPw2, setTeamPw2, { secure: true, placeholder: s('password2_ph') })}
                    {errLine('team-add')}
                    {saveBtn('team-add', s('settings.create_team_login_btn'), 'liquid', () => {
                      if (teamUser.trim().length < 3) return fail('team-add', s('required'));
                      if (teamPw.length < 8) return fail('team-add', s('pw_short'));
                      if (teamPw !== teamPw2) return fail('team-add', s('pw_mismatch'));
                      void run('team-add', async () => {
                        await apiRequest('/settings/team-logins', {
                          method: 'POST',
                          body: { username: teamUser.trim(), password: teamPw, password2: teamPw2 },
                        });
                        setTeamUser('');
                        setTeamPw('');
                        setTeamPw2('');
                      });
                    })}
                    <Text style={styles.rowSub}>{s('settings.team_note')}</Text>
                  </View>
                ) : (
                  <NoteLine icon="lock-closed-outline" text={s('settings.access_owner_only')} />
                )}
              </>
            ))}

            {section('sec-password', s('settings.change_password_btn'), s('settings.own_password'), idx++, (
              <View style={styles.formBlock}>
                {field(s('settings.old_password'), curPw, setCurPw, { secure: true, placeholder: s('settings.old_password_ph') })}
                {field(s('settings.new_password'), newPw, setNewPw, { secure: true, placeholder: s('settings.new_password_ph') })}
                {field(s('settings.new_password2'), newPw2, setNewPw2, { secure: true, placeholder: s('settings.new_password2_ph') })}
                {errLine('password')}
                {saveBtn('password', s('settings.change_password_btn'), 'confirm', () => {
                  if (!curPw) return fail('password', s('required'));
                  if (newPw.length < 8) return fail('password', s('pw_short'));
                  if (newPw !== newPw2) return fail('password', s('pw_mismatch'));
                  void run('password', async () => {
                    await apiRequest('/settings/password', {
                      method: 'POST',
                      body: { current_password: curPw, new_password: newPw, new_password2: newPw2 },
                    });
                    setCurPw('');
                    setNewPw('');
                    setNewPw2('');
                  });
                })}
                <Text style={styles.rowSub}>{s('settings.password_note')}</Text>
                {sessionWarning ? (
                  <NoteLine icon="phone-portrait-outline" text={sessionWarning} />
                ) : null}
                {field(t('auth.forgot_sub'), recoveryEmail, setRecoveryEmailText, {
                  placeholder: 'owner@example.com',
                })}
                {errLine('recovery')}
                {saveBtn('recovery', t('auth.forgot'), 'confirm', () => {
                  if (!recoveryEmail.trim()) {
                    return fail('recovery', s('required'));
                  }
                  void (async () => {
                    setBtnState((b) => ({ ...b, recovery: 'busy' }));
                    try {
                      const r = await setRecoveryEmail(
                        recoveryEmail.trim(),
                      );
                      setBtnState((b) => ({ ...b, recovery: 'success' }));
                      // email_ready sach server bolta hai — setup
                      // baki ho to wahi saaf message dikhega.
                      showToast(
                        r.message ?? s('saved'),
                        r.email_ready ? 'success' : null,
                      );
                      setTimeout(
                        () => setBtnState((b) => ({ ...b, recovery: 'idle' })),
                        1000,
                      );
                    } catch (e) {
                      setBtnState((b) => ({ ...b, recovery: 'idle' }));
                      fail('recovery', actionError(e));
                    }
                  })();
                })}
              </View>
            ))}

            {section('sec-data', s('settings.data_security'), undefined, idx++, (
              <>
                {onOpenTestChat ? (
                  <Pressable onPress={onOpenTestChat} accessibilityRole="button" accessibilityLabel={s('settings.open_test_chat')} style={styles.row}>
                    <View style={styles.iconBox}><Ionicons name="chatbubble-outline" size={19} color={colors.accentDeep} /></View>
                    <View style={styles.main}>
                      <Text style={styles.rowTitle}>{s('settings.open_test_chat')}</Text>
                      <Text style={styles.rowSub}>{s('test_chat_sub')}</Text>
                    </View>
                    <Ionicons name="chevron-forward" size={18} color={colors.faint} />
                  </Pressable>
                ) : null}
                {isOwner && onOpenSetup ? (
                  <Pressable onPress={onOpenSetup} accessibilityRole="button" accessibilityLabel={s('settings.see_onboarding')} style={[styles.row, onOpenTestChat ? styles.rowBorderTop : undefined]}>
                    <View style={styles.iconBox}><Ionicons name="shield-checkmark-outline" size={19} color={colors.accentDeep} /></View>
                    <View style={styles.main}>
                      <Text style={styles.rowTitle}>{s('settings.see_onboarding')}</Text>
                      <Text style={styles.rowSub}>{s('settings.see_onboarding_sub')}</Text>
                    </View>
                    <Ionicons name="chevron-forward" size={18} color={colors.faint} />
                  </Pressable>
                ) : null}
                <View style={[styles.formBlock, onOpenTestChat || (isOwner && onOpenSetup) ? styles.rowBorderTop : undefined]}>
                  <Text style={styles.rowSub}>{s('data_note')}</Text>
                </View>
              </>
            ))}

            {onLogout ? (
              <Pressable onPress={onLogout} accessibilityRole="button" accessibilityLabel={t('more.logout')} hitSlop={6} style={styles.logoutBtn}>
                <Text style={styles.logoutText}>{t('more.logout')}</Text>
              </Pressable>
            ) : null}
          </>
        ) : null}
      </ScrollView>
      <Modal
        visible={!!pendingLogo}
        transparent
        animationType="fade"
        onRequestClose={() => { if (!logoBusy) setPendingLogo(null); }}
      >
        <View style={styles.modalScrim}>
          <View style={styles.modalCard} accessibilityViewIsModal>
            <Text style={styles.modalTitle}>{s('settings.logo_preview_title')}</Text>
            <Text style={styles.modalSub}>{s('settings.logo_preview_sub')}</Text>
            {pendingLogo ? (
              <>
                <View style={styles.previewRow}>
                  <Image source={{ uri: pendingLogo.uri }} style={styles.previewRound} accessibilityLabel={s('settings.logo_label')} />
                  <Image source={{ uri: pendingLogo.uri }} style={styles.previewSquare} accessibilityLabel={s('settings.logo_label')} />
                </View>
                <View style={styles.previewTopbar}>
                  <Image source={{ uri: pendingLogo.uri }} style={styles.previewTopAvatar} accessibilityLabel={s('settings.logo_label')} />
                  <View style={styles.main}>
                    <Text style={styles.profileName} numberOfLines={1}>{pName || '—'}</Text>
                    <Text style={styles.rowSub}>{bizType.charAt(0).toUpperCase() + bizType.slice(1)}</Text>
                  </View>
                </View>
                {pendingLogo.size > 0 ? (
                  <Text style={styles.previewSize}>
                    <Text style={styles.boldInk}>{(pendingLogo.size / 1024).toFixed(0)} KB</Text>
                    {' · 1 MB'}
                  </Text>
                ) : null}
                {pendingLogo.size > 1024 * 1024 ? (
                  <Text style={styles.previewError}>
                    {s('settings.logo_too_big', { size: `${(pendingLogo.size / (1024 * 1024)).toFixed(1)} MB` })}
                  </Text>
                ) : null}
              </>
            ) : null}
            {errors.logo ? <Text style={styles.previewError}>{errors.logo}</Text> : null}
            <Pressable
              onPress={() => void uploadPendingLogo()}
              disabled={logoBusy || (pendingLogo?.size ?? 0) > 1024 * 1024}
              accessibilityRole="button"
              accessibilityLabel={s('settings.logo_use')}
              hitSlop={6}
              style={[styles.modalPrimary, (logoBusy || (pendingLogo?.size ?? 0) > 1024 * 1024) && styles.modalPrimaryOff]}
            >
              {logoBusy ? (
                <ActivityIndicator color="#fff" />
              ) : (
                <>
                  <Ionicons name="checkmark-circle" size={18} color="#fff" />
                  <Text style={styles.primaryText}>{s('settings.logo_use')}</Text>
                </>
              )}
            </Pressable>
            <View style={styles.modalBtnRow}>
              <Pressable
                onPress={() => { setPendingLogo(null); void pickLogo(); }}
                disabled={logoBusy}
                accessibilityRole="button"
                accessibilityLabel={s('settings.logo_choose_another')}
                hitSlop={6}
                style={styles.modalGhost}
              >
                <Text style={styles.editText}>{s('settings.logo_choose_another')}</Text>
              </Pressable>
              <Pressable
                onPress={() => setPendingLogo(null)}
                disabled={logoBusy}
                accessibilityRole="button"
                accessibilityLabel={s('settings.logo_cancel')}
                hitSlop={6}
                style={styles.modalGhost}
              >
                <Text style={styles.editText}>{s('settings.logo_cancel')}</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
      {/* Audit-2: staff deactivate 409 — booking list (backend
          message) + reassign picker + confirm. Confirm par
          confirm_with_bookings:true aur chuna staff ho to
          reassign_to_staff_id jata hai. */}
      <Modal
        visible={!!staffBookings}
        transparent
        animationType="fade"
        onRequestClose={() => {
          if (!staffBookings?.busy) setStaffBookings(null);
        }}
      >
        <View style={styles.modalScrim}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>
              {s('settings.staff_bookings_title')}
            </Text>
            <Text style={styles.bookingListText}>
              {staffBookings?.message ?? ''}
            </Text>
            {reassignCandidates.length ? (
              <>
                <Text style={styles.rowSub}>
                  {s('settings.staff_bookings_hint', {
                    name: staffBookings?.staffName ?? '',
                  })}
                </Text>
                <View style={styles.chipRow}>
                  {reassignCandidates.map((cand) => {
                    const active = staffBookings?.picked
                      && staffBookings.reassignId === cand.id;
                    return (
                      <Pressable
                        key={cand.id}
                        disabled={staffBookings?.busy}
                        onPress={() => setStaffBookings((prev) => (
                          prev
                            ? { ...prev, reassignId: cand.id, picked: true }
                            : prev
                        ))}
                        accessibilityRole="button"
                        accessibilityLabel={cand.name}
                        accessibilityState={{
                          selected: !!active,
                          disabled: !!staffBookings?.busy,
                        }}
                        hitSlop={6}
                      >
                        {active ? (
                          <Gradient colors={GRADIENTS.chip} style={styles.chipActive}>
                            <Text style={styles.chipTextActive}>{cand.name}</Text>
                          </Gradient>
                        ) : (
                          <View style={styles.chip}>
                            <Text style={styles.chipText}>{cand.name}</Text>
                          </View>
                        )}
                      </Pressable>
                    );
                  })}
                  <Pressable
                    disabled={staffBookings?.busy}
                    onPress={() => setStaffBookings((prev) => (
                      prev
                        ? { ...prev, reassignId: null, picked: true }
                        : prev
                    ))}
                    accessibilityRole="button"
                    accessibilityLabel={s('settings.staff_reassign_none', {
                      name: staffBookings?.staffName ?? '',
                    })}
                    accessibilityState={{
                      selected: !!staffBookings?.picked
                        && staffBookings.reassignId === null,
                      disabled: !!staffBookings?.busy,
                    }}
                    hitSlop={6}
                  >
                    {staffBookings?.picked
                    && staffBookings.reassignId === null ? (
                      <Gradient colors={GRADIENTS.chip} style={styles.chipActive}>
                        <Text style={styles.chipTextActive}>
                          {s('settings.staff_reassign_none', {
                            name: staffBookings.staffName,
                          })}
                        </Text>
                      </Gradient>
                    ) : (
                      <View style={styles.chip}>
                        <Text style={styles.chipText}>
                          {s('settings.staff_reassign_none', {
                            name: staffBookings?.staffName ?? '',
                          })}
                        </Text>
                      </View>
                    )}
                  </Pressable>
                </View>
              </>
            ) : (
              <Text style={styles.rowSub}>
                {s('settings.staff_no_other_active')}
              </Text>
            )}
            {staffBookings
              ? errLine(`staff-del-${staffBookings.staffId}`)
              : null}
            <Pressable
              disabled={!reassignCanConfirm}
              onPress={() => {
                if (!staffBookings || !reassignCanConfirm) return;
                const target = staffBookings;
                setStaffBookings({ ...target, busy: true });
                void deactivateStaff(
                  target.staffId,
                  target.staffName,
                  true,
                  target.reassignId,
                ).then((ok) => {
                  // Fail ho to popup khula rahe, error yahin
                  // dikhega (errLine upar); safal ho to band.
                  setStaffBookings((prev) => (
                    ok ? null : (prev ? { ...prev, busy: false } : prev)
                  ));
                });
              }}
              accessibilityRole="button"
              accessibilityLabel={s('settings.staff_deactivate')}
              accessibilityState={{
                disabled: !reassignCanConfirm,
                busy: !!staffBookings?.busy,
              }}
              hitSlop={6}
              style={[
                styles.modalPrimary,
                !reassignCanConfirm && styles.modalPrimaryOff,
              ]}
            >
              {staffBookings?.busy ? (
                <ActivityIndicator color="#fff" />
              ) : (
                <Text style={styles.primaryText}>
                  {s('settings.staff_deactivate')}
                </Text>
              )}
            </Pressable>
            <View style={styles.modalBtnRow}>
              <Pressable
                disabled={staffBookings?.busy}
                onPress={() => setStaffBookings(null)}
                accessibilityRole="button"
                accessibilityLabel={t('common.confirm_no')}
                hitSlop={6}
                style={styles.modalGhost}
              >
                <Text style={styles.editText}>{t('common.confirm_no')}</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
      {/* Staff services picker — approved design: search +
          checklist bottom sheet, Done se band, save card wale
          Save services se hi hota hai (purana behaviour). */}
      <Modal
        visible={!!sheetStaff}
        transparent
        animationType="slide"
        onRequestClose={() => setSvcSheetStaffId(null)}
      >
        <KeyboardAvoidingView
          behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
          style={styles.sheetWrap}
        >
          <Pressable
            style={styles.sheetScrim}
            onPress={() => setSvcSheetStaffId(null)}
            accessibilityRole="button"
            accessibilityLabel={s('settings.staff_services_done')}
          />
          <View style={styles.sheetCard} accessibilityViewIsModal>
            <View style={styles.sheetHandle} />
            <Text style={styles.sheetTitle}>
              {sheetStaff ? s('settings.staff_services_title', { name: sheetStaff.name }) : ''}
            </Text>
            <Text style={styles.rowSub}>
              {s('settings.staff_services_selected', { count: String(sheetSelected.length) })}
            </Text>
            <View style={styles.sheetSearch}>
              <Ionicons name="search-outline" size={18} color={colors.muted} />
              <TextInput
                value={svcSearch}
                onChangeText={setSvcSearch}
                placeholder={s('settings.staff_services_search')}
                placeholderTextColor={colors.faint}
                autoCapitalize="none"
                autoCorrect={false}
                returnKeyType="search"
                accessibilityLabel={s('settings.staff_services_search')}
                style={styles.sheetSearchInput}
              />
              {svcSearch ? (
                <Pressable
                  onPress={() => setSvcSearch('')}
                  accessibilityRole="button"
                  accessibilityLabel={s('settings.staff_services_clear')}
                  hitSlop={8}
                >
                  <Ionicons name="close-circle" size={18} color={colors.muted} />
                </Pressable>
              ) : null}
            </View>
            <ScrollView
              style={styles.sheetList}
              keyboardShouldPersistTaps="handled"
              showsVerticalScrollIndicator={false}
            >
              {sheetRows.length === 0 ? (
                <Text style={styles.sheetEmpty}>{s('settings.staff_services_no_match')}</Text>
              ) : sheetRows.map((svc) => {
                const active = sheetSelected.includes(svc.id);
                return (
                  <Pressable
                    key={svc.id}
                    onPress={() => { if (sheetStaff) toggleSvc(sheetStaff.id, svc.id); }}
                    accessibilityRole="checkbox"
                    accessibilityLabel={svc.name}
                    accessibilityState={{ checked: active }}
                    hitSlop={4}
                    style={({ pressed }) => [styles.sheetRow, pressed && styles.sheetRowPressed]}
                  >
                    <View style={styles.main}>
                      <Text style={styles.sheetRowName} numberOfLines={1}>{svc.name}</Text>
                      {svc.price > 0 ? (
                        <Text style={styles.rowSub}>₹{svc.price.toLocaleString('en-IN')}</Text>
                      ) : null}
                    </View>
                    <View style={[styles.sheetCheck, active && styles.sheetCheckOn]}>
                      {active ? <Ionicons name="checkmark" size={15} color="#fff" /> : null}
                    </View>
                  </Pressable>
                );
              })}
            </ScrollView>
            {sheetSelected.length <= 1 ? (
              <Text style={styles.sheetNote}>{s('settings.staff_services_min_one')}</Text>
            ) : null}
            <View style={styles.sheetFoot}>
              <Text style={styles.svcCount}>
                {s('settings.staff_services_selected', { count: String(sheetSelected.length) })}
              </Text>
              <Pressable
                onPress={() => setSvcSheetStaffId(null)}
                accessibilityRole="button"
                accessibilityLabel={s('settings.staff_services_done')}
                hitSlop={6}
                style={({ pressed }) => [styles.sheetDone, pressed && styles.svcSummaryPressed]}
              >
                <Gradient colors={GRADIENTS.primary} style={styles.btnBg} />
                <Text style={styles.primaryText}>{s('settings.staff_services_done')}</Text>
              </Pressable>
            </View>
          </View>
        </KeyboardAvoidingView>
      </Modal>
      <ConfirmPopup
        visible={!!confirm}
        title={t('common.confirm_title')}
        message={confirm?.message ?? ''}
        confirmLabel={t('common.confirm_yes')}
        cancelLabel={t('common.confirm_no')}
        danger={confirm?.danger}
        busy={confirmBusy}
        onConfirm={() => {
          if (!confirm || confirmBusy) return;
          setConfirmBusy(true);
          void confirm
            .run()
            .catch(() => undefined)
            .finally(() => {
              setConfirmBusy(false);
              setConfirm(null);
            });
        }}
        onCancel={() => setConfirm(null)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  content: { padding: 16, paddingBottom: 32, gap: 12, width: '100%', maxWidth: 560, alignSelf: 'center' },
  backBtn: { flexDirection: 'row', alignItems: 'center', gap: 2, minHeight: 44, alignSelf: 'flex-start' },
  backText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  navChips: { gap: 8, paddingVertical: 2 },
  navChip: { minHeight: 36, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 12, borderRadius: 999, borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: '#fff' },
  navChipText: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.brandDeep },
  navChipActive: { backgroundColor: colors.brand, borderColor: colors.brand },
  navChipTextActive: { fontFamily: fonts.bodyBold, color: '#fff' },
  secHead: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 10, marginTop: 8, marginBottom: 6, paddingHorizontal: 2 },
  secTitle: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: colors.brandInk },
  secSub: { flexShrink: 1, textAlign: 'right', fontFamily: fonts.body, fontSize: 12, color: colors.muted },
  card: { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, overflow: 'hidden', paddingVertical: 4 },
  staffCard: { marginBottom: 10 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 11, paddingHorizontal: 13, paddingVertical: 11, minHeight: 58 },
  rowBorderTop: { borderTopWidth: 1, borderTopColor: colors.line },
  rowOff: { backgroundColor: '#F8FAFC', borderStyle: 'dashed' }, // inactive: halka bg, opacity nahi (faded+chaukor box)
  iconBox: { width: 36, height: 36, borderRadius: 10, backgroundColor: colors.surface2, alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  waIcon: { backgroundColor: '#E7F6EC' },
  main: { flex: 1, gap: 1 },
  rowTitle: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.ink2 },
  rowSub: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 18, color: '#45698C' },
  profileName: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  logoWrap: { position: 'relative', flexShrink: 0 },
  logoBadge: { position: 'absolute', right: -2, bottom: -2, width: 20, height: 20, borderRadius: 10, backgroundColor: colors.brand, borderWidth: 2, borderColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  logoBtn: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 42, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13, borderRadius: 12, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: colors.surface2 },
  logoRemoveBtn: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 42, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 14, borderRadius: 12, borderWidth: 1.5, borderColor: '#FECACA', backgroundColor: '#FEF2F2' },
  logoRemoveText: { fontFamily: fonts.bodyBold, fontSize: 13, color: '#DC2626' },
  modalScrim: { flex: 1, backgroundColor: colors.scrim, alignItems: 'center', justifyContent: 'center', padding: 20 },
  modalCard: { width: '100%', maxWidth: 420, backgroundColor: '#fff', borderRadius: 20, padding: 20, gap: 12, shadowColor: '#14509E', shadowOpacity: 0.22, shadowRadius: 24, shadowOffset: { width: 0, height: 10 }, elevation: 8 },
  modalTitle: { fontFamily: fonts.heading, fontSize: 21, color: colors.brandInk, textAlign: 'center' },
  modalSub: { fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: colors.ink3, textAlign: 'center' },
  previewRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 18, paddingVertical: 4 },
  previewRound: { width: 104, height: 104, borderRadius: 52, borderWidth: 2, borderColor: colors.line, backgroundColor: colors.surface2 },
  previewSquare: { width: 88, height: 88, borderRadius: 24, borderWidth: 2, borderColor: colors.line, backgroundColor: colors.surface2 },
  previewTopbar: { flexDirection: 'row', alignItems: 'center', gap: 11, borderWidth: 1, borderColor: colors.line, borderRadius: 14, backgroundColor: colors.bg, paddingHorizontal: 13, paddingVertical: 10 },
  previewTopAvatar: { width: 42, height: 42, borderRadius: 21, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface2 },
  previewSize: { fontFamily: fonts.body, fontSize: 12.5, color: colors.ink3, textAlign: 'center' },
  previewError: { fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 19, color: '#DC2626', textAlign: 'center' },
  modalPrimary: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, minHeight: 44, paddingVertical: 9, paddingHorizontal: 13, borderRadius: 13, backgroundColor: colors.brand },
  modalPrimaryOff: { backgroundColor: '#9FB6CC' },
  modalBtnRow: { flexDirection: 'row', gap: 8 },
  modalGhost: { flex: 1, minHeight: 43, alignItems: 'center', justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13, borderRadius: 12, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff' },
  editBtn: { minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 14, borderRadius: 11, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignSelf: 'flex-start' },
  editText: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.brandDeep },
  formBlock: { paddingHorizontal: 13, paddingVertical: 11, gap: 10 },
  typeBlock: { paddingHorizontal: 13, paddingVertical: 11, gap: 6, borderTopWidth: 1, borderTopColor: colors.line },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: '#fff', borderRadius: 12, minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13 },
  chipActive: { borderWidth: 1, borderColor: 'transparent', borderRadius: 12, minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13 }, // elevation nahi: Android chaukor shadow-box,
  chipDisabled: { opacity: 0.55 },
  chipPressed: { transform: [{ scale: 0.96 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: colors.ink2 },
  chipTextActive: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#fff' },
  fieldWrap: { gap: 5 },
  fieldLabel: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.ink2 },
  input: { minHeight: 43, borderWidth: 1.5, borderColor: colors.lineStrong, borderRadius: 12, paddingVertical: 9, paddingHorizontal: 13, fontFamily: fonts.body, fontSize: 15, color: colors.ink2, backgroundColor: '#fff' },
  inputDisabled: { backgroundColor: colors.surface2, color: colors.muted },
  guideText: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 18, color: '#45698C', paddingHorizontal: 13, paddingBottom: 11 },
  hoursRow: { gap: 8, paddingHorizontal: 13, paddingVertical: 10 },
  hoursTop: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 32 },
  dayLabel: { flex: 1, fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  dayLabelOff: { color: colors.muted },
  stateChip: { flexDirection: 'row', alignItems: 'center', gap: 5, borderRadius: 999, paddingHorizontal: 9, paddingVertical: 4 },
  stateChipOpen: { backgroundColor: colors.okBg },
  stateChipClosed: { backgroundColor: colors.badBg },
  stateDot: { width: 7, height: 7, borderRadius: 4 },
  stateDotOpen: { backgroundColor: '#16A34A' },
  stateDotClosed: { backgroundColor: colors.badSolid },
  stateChipText: { fontFamily: fonts.bodyBold, fontSize: 12 },
  stateTextOpen: { color: colors.ok },
  stateTextClosed: { color: colors.bad },
  hoursInputs: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  hoursDash: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.muted },
  timeInput: { width: 72, minHeight: 44, borderWidth: 1.5, borderColor: colors.lineStrong, borderRadius: 10, paddingVertical: 9, paddingHorizontal: 12, textAlign: 'center', fontFamily: fonts.bodySemi, fontSize: 14, color: colors.ink2, backgroundColor: '#fff' },
  halfChip: { fontFamily: fonts.bodyBold, fontSize: 11, color: '#B45309', backgroundColor: '#FEF3D8', borderRadius: 999, paddingHorizontal: 8, paddingVertical: 3, overflow: 'hidden' },
  comingHead: { paddingHorizontal: 13, paddingTop: 12, paddingBottom: 2, borderTopWidth: 1, borderTopColor: colors.line, gap: 1 },
  stepper: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  stepBtn: { width: 44, height: 44, borderRadius: 12, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: colors.surface2, alignItems: 'center', justifyContent: 'center' },
  stepText: { fontFamily: fonts.bodyBold, fontSize: 18, color: colors.brandDeep },
  stepVal: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk, minWidth: 52, textAlign: 'center' },
  numInput: { width: 84, minHeight: 43, borderWidth: 1.5, borderColor: colors.lineStrong, borderRadius: 12, paddingVertical: 9, paddingHorizontal: 12, textAlign: 'center', fontFamily: fonts.bodySemi, fontSize: 15, color: colors.ink2, backgroundColor: '#fff' },
  volBar: { height: 6, borderRadius: 3, backgroundColor: colors.surface3, marginTop: 8, overflow: 'hidden' },
  volFill: { height: 6, borderRadius: 3, backgroundColor: colors.brand },
  emptyBig: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  twoCol: { flexDirection: 'row', gap: 8 },
  col: { flex: 1, minWidth: 0 },
  dangerBtn: { minHeight: 44, flexDirection: 'row', alignItems: 'center', gap: 8, justifyContent: 'center', alignSelf: 'flex-start', paddingVertical: 9, paddingHorizontal: 12 },
  dangerText: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#DC2626' },
  errorText: { fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 19, color: '#DC2626', paddingHorizontal: 13, paddingVertical: 6 },
  saveOuter: { marginHorizontal: 13, marginVertical: 8 },
  primaryBtn: { minHeight: 44, borderRadius: 13, alignItems: 'center', justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13, overflow: 'hidden' },
  btnBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  chipRowOneLine: { flexDirection: 'row', flexWrap: 'nowrap', gap: 8 },
  chipFlex: { flex: 1 },
  chipSmall: { paddingHorizontal: 4, paddingVertical: 9, minHeight: 44, alignItems: 'center' },
  chipTextSmall: { fontSize: 12 },
  boldInk: { fontFamily: fonts.bodyBold, color: colors.ink2 },
  sundayBold: { fontFamily: fonts.bodyBold, color: '#DC2626' },
  waTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  waDot: { width: 11, height: 11, borderRadius: 6 },
  waTitle: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.ink2 },
  waBtnRow: { flexDirection: 'row', gap: 8 },
  waBtn: { minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 14, borderRadius: 12, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff' },
  waBtnText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  googleMain: { minWidth: 0 },
  // Status pill: app ke Badge chip jaisa (radius 999, padding 4/9,
  // 11.5 bold, 6px dot) — rang state se inline aata hai.
  googlePill: { alignSelf: 'flex-start', maxWidth: '100%', flexDirection: 'row', alignItems: 'center', gap: 5, borderRadius: 999, paddingVertical: 4, paddingHorizontal: 9, marginTop: 3 },
  googlePillText: { fontFamily: fonts.bodyBold, fontSize: 11.5, letterSpacing: 0.2, flexShrink: 1 },
  googleDot: { width: 6, height: 6, borderRadius: 3, flexShrink: 0 },
  // Connect button (Prakash 28 Dec, professional redesign): filled
  // gradient blue (Login/Done wali bhasha), white bold + icon, halki
  // shadow. Teeno state ek size (132x46) taaki row jump na kare.
  googleBtn: { minWidth: 132, height: 42, alignItems: 'center', justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13, borderRadius: 14, backgroundColor: '#fff', flexShrink: 0, shadowColor: '#1D7FE0', shadowOpacity: 0.28, shadowRadius: 10, shadowOffset: { width: 0, height: 4 }, elevation: 4 },
  googleBtnBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, borderRadius: 14 },
  googleBtnInner: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  googleBtnDanger: { borderWidth: 1.5, borderColor: '#FECACA', shadowColor: '#DC2626', shadowOpacity: 0.12, elevation: 2 },
  googleBtnWarn: { shadowColor: '#D97706', shadowOpacity: 0.3 },
  googleBtnPressed: { transform: [{ scale: 0.97 }], opacity: 0.92 },
  googleBtnBusy: { opacity: 0.65 },
  googleBtnText: { fontFamily: fonts.bodyBold, fontSize: 14.5, letterSpacing: 0.2, color: '#fff' },
  googleBtnTextDanger: { color: '#DC2626' },
  hoursField: { flex: 1, minWidth: 0 },
  soundChip: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  holidayEmpty: { alignItems: 'center', paddingHorizontal: 13, paddingVertical: 22, gap: 4 },
  holidayEmptyTitle: { fontFamily: fonts.bodyBold, fontSize: 16.5, color: colors.brandInk, textAlign: 'center' },
  holidayEmptySub: { fontFamily: fonts.body, fontSize: 13.5, color: '#45698C', textAlign: 'center' },
  holidayAdd: { backgroundColor: colors.surface2 },
  activateBtn: { minHeight: 43, justifyContent: 'center', alignSelf: 'flex-start', paddingVertical: 9, paddingHorizontal: 14, borderRadius: 12, borderWidth: 1.5, borderColor: '#86EFAC', backgroundColor: '#F0FDF4' },
  activateText: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#15803D' },
  logoutBtn: { minHeight: 44, borderRadius: 13, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13 },
  logoutText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
  // Audit-2 booking list (409 message) popup ke andar.
  bookingListText: { fontFamily: fonts.body, fontSize: 13.5, lineHeight: 20, color: colors.ink2 },
  // Staff services summary + picker sheet (approved design).
  svcHeadRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  svcHeadTitle: { flex: 1, minWidth: 0 },
  svcCount: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.muted },
  svcSummary: { flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 56, paddingHorizontal: 12, paddingVertical: 9, borderRadius: 14, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface2 },
  svcSummaryPressed: { opacity: 0.85, transform: [{ scale: 0.99 }] },
  svcSummaryText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.ink2 },
  svcTextBtn: { minHeight: 36, justifyContent: 'center', paddingVertical: 6 },
  svcClearText: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.muted },
  staffDangerRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  staffDangerBtn: { minHeight: 44, flexDirection: 'row', alignItems: 'center', gap: 6, justifyContent: 'center', paddingVertical: 9 },
  sheetWrap: { flex: 1, justifyContent: 'flex-end' },
  sheetScrim: { ...StyleSheet.absoluteFill, backgroundColor: colors.scrim },
  sheetCard: { maxHeight: '84%', backgroundColor: '#fff', borderTopLeftRadius: 22, borderTopRightRadius: 22, paddingHorizontal: 16, paddingTop: 8, paddingBottom: 14, gap: 8, shadowColor: '#14509E', shadowOpacity: 0.22, shadowRadius: 24, shadowOffset: { width: 0, height: -6 }, elevation: 12 },
  sheetHandle: { alignSelf: 'center', width: 40, height: 4, borderRadius: 2, backgroundColor: colors.lineStrong, marginBottom: 4 },
  sheetTitle: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk },
  sheetSearch: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 12, borderRadius: 12, backgroundColor: colors.surface2 },
  sheetSearchInput: { flex: 1, minWidth: 0, fontFamily: fonts.body, fontSize: 15, color: colors.ink2, paddingVertical: 9 },
  sheetList: { flexGrow: 0 },
  sheetRow: { flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 52, paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: colors.line },
  sheetRowPressed: { opacity: 0.8 },
  sheetRowName: { fontFamily: fonts.bodySemi, fontSize: 14.5, color: colors.ink2 },
  sheetCheck: { width: 24, height: 24, borderRadius: 7, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  sheetCheckOn: { backgroundColor: colors.brand, borderColor: colors.brand },
  sheetEmpty: { fontFamily: fonts.body, fontSize: 13.5, color: colors.muted, textAlign: 'center', paddingVertical: 18 },
  sheetNote: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: '#B45309' },
  sheetFoot: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingTop: 6, borderTopWidth: 1, borderTopColor: colors.line },
  sheetDone: { minWidth: 132, minHeight: 46, borderRadius: 13, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 20, overflow: 'hidden' },
});
