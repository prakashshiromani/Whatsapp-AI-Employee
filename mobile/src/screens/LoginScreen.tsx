// Login screen — web ke asal source se hu-bahu match karke banayi gayi
// (27 Dec 2026, Prakash ka niyam: pehle web se match, phir banao):
//   app/templates/login.html  — layout, order, onboarding href
//   app/static/dashboard.css  — .login/.login-card/.login-brand/
//                               .login-mark/.field/.remember-row/
//                               .btn-primary/.login-hint/.login-divider/
//                               .login-alt/.login-signup/.login-foot
//   app/i18n.py               — login.* shabd (English default)
// Web se jaan-boojh kar sirf ek farak hai: web checkbox 7 din ka hai,
// app me login hamesha 15 din rehta hai (Prakash ka faisla), isliye
// checkbox tick dikhta hai aur line me 15 din saaf likha hai — nakli
// toggle nahi hai, neeche chhoti line me ye bata bhi diya hai.
// Neeche wala "Start a new setup" app ke ANDAR SignupScreen kholta
// hai — website redirect band (Prakash, 27 Dec 2026).
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { useRef, useState } from 'react';
import {
  ActivityIndicator,
  Animated,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { ApiError, forgotPassword } from '../api/client';
import { useSession } from '../auth/session';
import { FxButton } from '../components/FxButton';
import { useI18n } from '../i18n';
import { playSound } from '../sound';
import { colors, fonts } from '../theme';

// Web dashboard.css ke final token (theme.ts ke muted/faint purane
// snapshot ke hain, login me web ke asal final rang use kiye hain).
const WEB = {
  muted: '#45698C', // --muted
  faint: '#4D6F8F', // --faint
  bad: '#DC2626', // --bad
  badBg: '#FDECEC', // --bad-bg
  fieldBg: '#FBFDFF', // .field input background
} as const;

function errorText(e: unknown, t: (k: string) => string): string {
  if (e instanceof ApiError) {
    switch (e.code) {
      case 'invalid_credentials':
        return t('login.wrong');
      case 'rate_limited':
        {
          const m = /\d+/.exec(e.message ?? '');
          return m
            ? t('login.rate_limited').replace('{minutes}', m[0])
            : t('audit.err_rate');
        }
      case 'forbidden':
        // Team login ab app me chalega — forbidden ka matlab
        // login band hai, "app me nahi chalega" wala purana
        // message gaya. Galat password upar wala saaf error hi hai.
        return t('login.forbidden');
      case 'network_error':
        return t('login.network');
      default:
        // Server slow/deploy (500/502/503) bhi yahan aata hai —
        // use wrong password mat batao, asal wajah saaf bolo.
        return t('login.server_error');
    }
  }
  return t('login.server_error');
}

export function LoginScreen({
  notice,
  onSignup,
}: {
  notice?: string;
  onSignup: () => void;
}) {
  const { signIn } = useSession();
  const { t } = useI18n();
  const insets = useSafeAreaInsets();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loginDone, setLoginDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [focused, setFocused] = useState<'username' | 'password' | 'forgot' | null>(null);
  // Audit3-D forgot password: username/email par reset link.
  const [forgotOpen, setForgotOpen] = useState(false);
  const [forgotId, setForgotId] = useState('');
  const [forgotBusy, setForgotBusy] = useState(false);
  const [forgotMsg, setForgotMsg] = useState<string | null>(null);
  const usernameRef = useRef<any>(null);
  const passwordRef = useRef<any>(null);
  const forgotRef = useRef<any>(null);
  const shake = useRef(new Animated.Value(0)).current;

  // Web .shake: shakeX 280ms ease, 2 baar, ±6px.
  const runShake = () => {
    shake.setValue(0);
    Animated.sequence(
      [-6, 6, -6, 6, 0].map((v) =>
        Animated.timing(shake, {
          toValue: v,
          duration: 112,
          useNativeDriver: true,
        }),
      ),
    ).start();
  };

  const submit = async () => {
    if (busy) return;
    if (!username.trim() || !password) {
      setError(t('login.empty'));
      void playSound('error');
      runShake();
      return;
    }
    setBusy(true);
    setLoginDone(false);
    setError(null);
    try {
      // Tick wala success sirf tab, jab login asal me safal ho jaye.
      await signIn(username.trim(), password, () => setLoginDone(true));
      setPassword('');
      void playSound('success');
    } catch (e) {
      setError(errorText(e, t));
      void playSound('error');
      runShake();
    } finally {
      setBusy(false);
    }
  };

  const sendForgot = () => {
    if (forgotBusy || !forgotId.trim()) return;
    setForgotBusy(true);
    setForgotMsg(null);
    forgotPassword(forgotId.trim())
      .then(() => setForgotMsg(t('auth.forgot_sent')))
      .catch(() => setForgotMsg(t('login.network')))
      .finally(() => setForgotBusy(false));
  };

  return (
    <KeyboardAvoidingView
      style={styles.root}
      behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
    >
      {/* Web body.no-nav gradient background ka native roop:
          halki neeli roshni upar dono taraf, neeche #EFF6FF. */}
      <LinearGradient
        colors={['#DCEFFF', '#F5FAFF', '#EAF4FF']}
        locations={[0, 0.55, 1]}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
        style={StyleSheet.absoluteFill}
        pointerEvents="none"
      />
      <View style={styles.bgGlowLeft} pointerEvents="none" />
      <View style={styles.bgGlowRight} pointerEvents="none" />
      <View style={styles.bgRing} pointerEvents="none" />
      <ScrollView
        contentContainerStyle={[
          styles.content,
          { paddingTop: insets.top + 24, paddingBottom: insets.bottom + 24 },
        ]}
        keyboardShouldPersistTaps="always"
      >
        {/* Web .login-card: safed card, radius 20, fxSlide animation */}
        <View style={styles.cardWrap}>
          <View style={styles.card}>
            {/* Web .login-brand: beech me mark, heading, sub-line */}
            <View style={styles.brand}>
              {/* Web .login-mark: linear-gradient(135deg, #1D7FE0, #1668C4) */}
              <LinearGradient
                colors={['#1D7FE0', '#1668C4']}
                start={{ x: 0, y: 0 }}
                end={{ x: 1, y: 1 }}
                style={styles.mark}
              >
                <Text style={styles.markText}>AI</Text>
                <View style={styles.markBadge}>
                  <Ionicons name="sparkles" size={11} color="#fff" />
                </View>
              </LinearGradient>
              <Text style={styles.title} accessibilityRole="header">
                {t('login.title')}
              </Text>
              <Text style={styles.sub}>{t('login.sub')}</Text>
            </View>

            {forgotOpen ? (
              <View>
                <Pressable
                  onPress={() => { setForgotOpen(false); setForgotMsg(null); }}
                  accessibilityRole="button"
                  accessibilityLabel={t('auth.back_login')}
                  hitSlop={8}
                  style={({ pressed }) => [styles.backRow, pressed && styles.backPressed]}
                >
                  <Ionicons name="arrow-back" size={18} color={colors.brandDeep} />
                  <Text style={styles.backText}>{t('auth.back_login')}</Text>
                </Pressable>
                <Text style={styles.forgotTitle} accessibilityRole="header">{t('auth.forgot_title')}</Text>
                <Text style={styles.forgotSub}>{t('auth.forgot_sub')}</Text>
                <Text style={styles.label}>{t('auth.forgot_id')}</Text>
                <View
                  style={[styles.field, focused === 'forgot' && styles.fieldFocus]}
                  onTouchStart={() => { if (focused !== 'forgot') forgotRef.current?.focus(); }}
                >
                  <View style={styles.iconTile} pointerEvents="none"><Ionicons name="mail-outline" size={18} color={colors.brandDeep} /></View>
                  <TextInput
                    ref={forgotRef}
                    style={styles.input}
                    value={forgotId}
                    onChangeText={setForgotId}
                    placeholder={t('auth.forgot_ph')}
                    placeholderTextColor={WEB.faint}
                    editable={!forgotBusy}
                    keyboardType="email-address"
                    autoCapitalize="none"
                    autoCorrect={false}
                    autoComplete="username"
                    textContentType="username"
                    returnKeyType="send"
                    onSubmitEditing={sendForgot}
                    onFocus={() => setFocused('forgot')}
                    onBlur={() => setFocused(null)}
                    accessibilityLabel={t('auth.forgot_id')}
                  />
                </View>
                <View style={[styles.btnShadow, styles.forgotSendWrap]}>
                  <FxButton
                    variant="liquid"
                    state={forgotBusy ? 'busy' : 'idle'}
                    disabled={forgotBusy || !forgotId.trim()}
                    onPress={sendForgot}
                    accessibilityLabel={t('auth.forgot_send')}
                    style={styles.btn}
                    background={<LinearGradient colors={['#4DB2F0', '#1D7FE0']} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={StyleSheet.absoluteFill} />}
                    busyContent={<><ActivityIndicator color="#fff" size="small" /><Text style={styles.btnText}>{t('common.loading')}</Text></>}
                  >
                    <Text style={styles.btnText}>{t('auth.forgot_send')}</Text>
                    <Ionicons name="arrow-forward" size={18} color="#fff" />
                  </FxButton>
                </View>
                {forgotMsg ? (
                  <View style={styles.info} accessibilityRole="alert">
                    <Text style={styles.infoText}>{forgotMsg}</Text>
                  </View>
                ) : null}
                <Text style={styles.hint}>{t('login.hint')}</Text>
              </View>
            ) : (
              <>
            {notice ? (
              <View style={styles.info} accessibilityRole="alert">
                <Text style={styles.infoText}>{notice}</Text>
              </View>
            ) : null}
            {error ? (
              <Animated.View
                style={[styles.errorBox, { transform: [{ translateX: shake }] }]}
                accessibilityRole="alert"
              >
                <Ionicons name="alert-circle" size={18} color={WEB.bad} />
                <Text style={styles.errorText}>{error}</Text>
              </Animated.View>
            ) : null}

            <Text style={styles.label}>{t('login.username')}</Text>
            <View
              style={[styles.field, focused === 'username' && styles.fieldFocus]}
              onTouchStart={() => { if (focused !== 'username') usernameRef.current?.focus(); }}
            >
              <View style={styles.iconTile} pointerEvents="none"><Ionicons name="person-outline" size={18} color={colors.brandDeep} /></View>
              <TextInput
                ref={usernameRef}
                style={styles.input}
                value={username}
                onChangeText={setUsername}
                placeholder={t('login.username_ph')}
                placeholderTextColor={WEB.faint}
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="username"
                textContentType="username"
                returnKeyType="next"
                onSubmitEditing={() => passwordRef.current?.focus()}
                onFocus={() => setFocused('username')}
                onBlur={() => setFocused(null)}
                accessibilityLabel={t('login.username')}
              />
            </View>

            <Text style={styles.label}>{t('login.password')}</Text>
            <View
              style={[styles.field, focused === 'password' && styles.fieldFocus]}
              onTouchStart={() => { if (focused !== 'password') passwordRef.current?.focus(); }}
            >
              <View style={styles.iconTile} pointerEvents="none"><Ionicons name="lock-closed-outline" size={18} color={colors.brandDeep} /></View>
              <TextInput
                ref={passwordRef}
                style={styles.input}
                value={password}
                onChangeText={setPassword}
                placeholder={t('login.password_ph')}
                placeholderTextColor={WEB.faint}
                secureTextEntry={!showPassword}
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="current-password"
                textContentType="password"
                returnKeyType="go"
                onSubmitEditing={submit}
                onFocus={() => setFocused('password')}
                onBlur={() => setFocused(null)}
                accessibilityLabel={t('login.password')}
              />
              <Pressable
                onPress={() => setShowPassword((v) => !v)}
                accessibilityRole="button"
                accessibilityLabel={
                  showPassword ? t('login.hide_password') : t('login.show_password')
                }
                accessibilityState={{ selected: showPassword }}
                hitSlop={10}
                style={styles.eyeBtn}
              >
                <Ionicons
                  name={showPassword ? 'eye-off-outline' : 'eye-outline'}
                  size={20}
                  color={showPassword ? colors.brandInk : WEB.muted}
                />
              </Pressable>
            </View>

            {/* Web .remember-row: tick wala checkbox + line. App me
                login hamesha 15 din hai, isliye tick laga dikhta hai
                aur line me 15 din saaf hai — ye nakli toggle nahi. */}
            <View
              style={styles.rememberRow}
              accessibilityRole="checkbox"
              accessibilityState={{ checked: true, disabled: true }}
              accessibilityLabel={t('login.remember15')}
            >
              <View style={styles.checkbox}>
                <Ionicons name="checkmark" size={14} color="#fff" />
              </View>
              <Text style={styles.rememberText}>{t('login.remember15')}</Text>
            </View>

            {/* Confirm/Success Transition style (FAROS reel, Prakash
                27 Dec): login chalte waqt progress fill, asal safalta
                par tick wala hara badlav. Rang web wala gradient hi
                hai — .btn-primary linear-gradient(135deg, #4DB2F0,
                #1D7FE0), shadow 0 4px 14px rgba(29,127,224,.30). */}
            <View style={styles.btnShadow}>
              <FxButton
                variant="liquid"
                state={loginDone ? 'success' : busy ? 'busy' : 'idle'}
                onPress={submit}
                disabled={busy}
                accessibilityLabel={t('login.submit')}
                style={styles.btn}
                background={
                  <LinearGradient
                    colors={['#4DB2F0', '#1D7FE0']}
                    start={{ x: 0, y: 0 }}
                    end={{ x: 1, y: 1 }}
                    style={StyleSheet.absoluteFill}
                  />
                }
                busyContent={
                  <>
                    <ActivityIndicator color="#fff" size="small" />
                    <Text style={styles.btnText}>{t('login.logging_in')}</Text>
                  </>
                }
                successContent={
                  <>
                    <Ionicons name="checkmark-circle" size={22} color="#15803D" />
                    <Text style={[styles.btnText, styles.btnTextSuccess]}>
                      {t('app.done')}
                    </Text>
                  </>
                }
              >
                <Text style={styles.btnText}>{t('login.submit')}</Text>
                <Ionicons name="arrow-forward" size={18} color="#fff" />
              </FxButton>
            </View>

            <Pressable
              hitSlop={6}
              onPress={() => {
                setForgotOpen(true);
                setForgotId(username.trim());
                setForgotMsg(null);
              }}
              accessibilityRole="button"
              accessibilityLabel={t('auth.forgot')}
              style={({ pressed }) => [styles.signupBtn, styles.forgotBtn, pressed && styles.signupPressed]}
            >
              <Text style={styles.signupText}>{t('auth.forgot')}</Text>
            </Pressable>

            {/* Web .login-hint */}
            <Text style={styles.hint}>{t('login.hint')}</Text>

            {/* Web .login-divider + .login-alt + signup ghost button */}
            <View style={styles.divider} />
            <Text style={styles.alt}>{t('login.new_here')}</Text>
            <Pressable
              onPress={onSignup}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel={t('login.signup_link')}
              style={({ pressed }) => [styles.signupBtn, pressed && styles.signupPressed]}
            >
              <Text style={styles.signupText}>{t('login.signup_link')}</Text>
            </Pressable>
              </>
            )}
          </View>
        </View>

        {/* Web .login-foot: card ke neeche, beech me */}
        <Text style={styles.foot}>{t('login.footer')}</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#EFF6FF', overflow: 'hidden' },
  bgGlowLeft: {
    position: 'absolute', top: -220, left: -190, width: 430, height: 430,
    borderRadius: 215, backgroundColor: 'rgba(56,189,248,0.16)',
  },
  bgGlowRight: {
    position: 'absolute', bottom: -240, right: -200, width: 440, height: 440,
    borderRadius: 220, backgroundColor: 'rgba(29,127,224,0.12)',
  },
  bgRing: {
    position: 'absolute', top: 64, right: -54, width: 150, height: 150,
    borderRadius: 75, borderWidth: 22, borderColor: 'rgba(56,189,248,0.14)',
  },
  content: { flexGrow: 1, justifyContent: 'center', paddingHorizontal: 18 },
  cardWrap: { width: '100%', maxWidth: 420, alignSelf: 'center' },
  card: {
    backgroundColor: colors.surface,
    borderWidth: 1, borderColor: 'rgba(191,219,254,0.9)',
    borderRadius: 26,
    paddingTop: 30, paddingHorizontal: 24, paddingBottom: 26,
    shadowColor: '#14509E', shadowOpacity: 0.14, shadowRadius: 32,
    shadowOffset: { width: 0, height: 16 }, elevation: 9,
  },
  brand: { alignItems: 'center', marginBottom: 24 },
  mark: {
    width: 64, height: 64, borderRadius: 20,
    alignItems: 'center', justifyContent: 'center', marginBottom: 16,
    shadowColor: colors.brand, shadowOpacity: 0.38, shadowRadius: 20,
    shadowOffset: { width: 0, height: 10 }, elevation: 7,
  },
  markBadge: {
    position: 'absolute', top: -6, right: -6, width: 22, height: 22,
    borderRadius: 11, backgroundColor: colors.accent,
    borderWidth: 2, borderColor: '#fff',
    alignItems: 'center', justifyContent: 'center',
  },
  markText: { color: '#fff', fontFamily: fonts.bodyBold, fontSize: 22, letterSpacing: 0.5 },
  title: {
    fontFamily: fonts.heading, fontSize: 30, lineHeight: 36,
    color: colors.brandInk, textAlign: 'center', marginBottom: 5,
  },
  sub: {
    fontFamily: fonts.bodyMedium, fontSize: 13.5, lineHeight: 19,
    color: WEB.muted, textAlign: 'center',
  },
  errorBox: {
    flexDirection: 'row', alignItems: 'center', gap: 8,
    backgroundColor: WEB.badBg, borderWidth: 1, borderColor: '#F5C6C6',
    borderRadius: 14, paddingVertical: 11, paddingHorizontal: 13, marginBottom: 18,
  },
  errorText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 18, color: WEB.bad },
  label: {
    fontFamily: fonts.bodyBold, fontSize: 13.5, letterSpacing: 0.2,
    color: colors.ink2, marginBottom: 8, marginLeft: 2,
  },
  field: {
    flexDirection: 'row', alignItems: 'center', gap: 8,
    backgroundColor: '#F8FBFF',
    borderWidth: 1.5, borderColor: colors.line,
    borderRadius: 16, minHeight: 44,
    paddingLeft: 12, paddingRight: 12, marginBottom: 16,
  },
  iconTile: {
    width: 38, height: 38, borderRadius: 12,
    backgroundColor: colors.surface2,
    alignItems: 'center', justifyContent: 'center',
  },
  fieldFocus: {
    borderColor: colors.brand, backgroundColor: '#fff',
    shadowColor: colors.brand, shadowOpacity: 0.16, shadowRadius: 10,
    shadowOffset: { width: 0, height: 3 },
  },
  input: {
    flex: 1, minHeight: 42, fontFamily: fonts.bodyMedium, fontSize: 15.5,
    color: colors.ink2, paddingVertical: 9, includeFontPadding: false,
    textAlignVertical: 'center',
  },
  eyeBtn: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  fieldHint: {
    fontFamily: fonts.bodyMedium, fontSize: 12.5, lineHeight: 17,
    color: WEB.muted, marginTop: 4, marginBottom: 14, marginLeft: 4,
  },
  btnShadow: {
    marginTop: 14,
    borderRadius: 16, shadowColor: colors.brand, shadowOpacity: 0.34,
    shadowRadius: 16, shadowOffset: { width: 0, height: 6 }, elevation: 5,
  },
  btn: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
    borderRadius: 16, minHeight: 44, paddingVertical: 9, paddingHorizontal: 14,
  },
  btnText: { fontFamily: fonts.bodyBold, fontSize: 16.5, letterSpacing: 0.2, color: '#fff' },
  btnTextSuccess: { color: '#15803D' },
  foot: {
    fontFamily: fonts.bodySemi, fontSize: 12, color: WEB.faint,
    textAlign: 'center', marginTop: 20,
  },

  info: {
    backgroundColor: colors.surface2, borderWidth: 1, borderColor: colors.line,
    borderRadius: 14, paddingVertical: 11, paddingHorizontal: 13, marginBottom: 18,
  },
  infoText: { fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 18, color: colors.brandInk },
  fieldSpacer: { height: 12 },
  rememberRow: {
    flexDirection: 'row', alignItems: 'center', gap: 8,
    minHeight: 44, paddingHorizontal: 2, paddingVertical: 4, marginTop: 4,
  },
  checkbox: {
    width: 22, height: 22, borderRadius: 7, backgroundColor: colors.brand,
    alignItems: 'center', justifyContent: 'center',
    shadowColor: colors.brand, shadowOpacity: 0.3, shadowRadius: 6,
    shadowOffset: { width: 0, height: 2 }, elevation: 2,
  },
  rememberText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: 13.5, lineHeight: 19, color: colors.ink2 },
  hint: {
    fontFamily: fonts.bodyMedium, fontSize: 12.5, lineHeight: 19,
    color: WEB.muted, textAlign: 'center', marginTop: 14, marginHorizontal: 6,
  },
  divider: { height: 1, backgroundColor: colors.line, marginTop: 22, marginBottom: 18 },
  alt: {
    fontFamily: fonts.bodyMedium, fontSize: 13.5, color: WEB.muted,
    textAlign: 'center', marginBottom: 12,
  },
  forgotBtn: { marginTop: 12 },
  backRow: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 44, alignSelf: 'flex-start', paddingRight: 12, marginBottom: 8 },
  backPressed: { opacity: 0.6 },
  backText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  forgotTitle: { fontFamily: fonts.heading, fontSize: 24, lineHeight: 30, color: colors.brandInk, marginBottom: 6 },
  forgotSub: { fontFamily: fonts.bodyMedium, fontSize: 13.5, lineHeight: 19, color: WEB.muted, marginBottom: 20 },
  forgotSendWrap: { marginTop: 2 },
  signupBtn: {
    minHeight: 44, borderRadius: 16, borderWidth: 1.5,
    borderColor: colors.lineStrong, backgroundColor: '#F8FBFF',
    alignItems: 'center', justifyContent: 'center',
    paddingVertical: 9, paddingHorizontal: 12,
  },
  signupPressed: { backgroundColor: colors.surface2, transform: [{ scale: 0.98 }] },
  signupText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
});
