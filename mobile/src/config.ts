// API base URL. Default Singapore Render service (Prakash, 27 Dec 2026).
// Local test ke liye mobile/.env me EXPO_PUBLIC_API_BASE_URL badal sakte ho,
// jaise http://192.168.1.5:8000 (PC ka LAN IP, phone aur PC ek hi Wi-Fi par).
const fromEnv = process.env.EXPO_PUBLIC_API_BASE_URL;

export const API_BASE_URL = (
  fromEnv && fromEnv.trim() ? fromEnv.trim() : 'https://whatsapp-ai-employee.onrender.com'
).replace(/\/+$/, '');

export const MOBILE_API = `${API_BASE_URL}/api/mobile/v1`;
