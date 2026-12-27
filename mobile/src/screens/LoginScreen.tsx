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
// Neeche wala "Naya setup shuru karo" web ke asal href
// /dashboard/signup ko live base ke saath kholta hai.
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { useRef, useState } from 'react';
import {
  ActivityIndicator,
  Animated,
  KeyboardAvoidingView,
  Linking,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { ApiError } from '../api/client';
import { useSession } from '../auth/session';
import { FxButton } from '../components/FxButton';
import { FxSlide } from '../components/fx';
import { API_BASE_URL } from '../config';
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

// Web login.html: <a class="btn-ghost btn-block login-signup"
// href="/dashboard/signup"> — wahi href, live base ke saath.
const SIGNUP_URL = `${API_BASE_URL}/dashboard/signup`;

function errorText(e: unknown, t: (k: string) => string): string {
  if (e instanceof ApiError) {
    switch (e.code) {
      case 'invalid_credentials':
        return t('login.wrong');
      case 'rate_limited':
        return t('login.rate_limited').replace('{minutes}', '15');
      case 'forbidden':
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

export function LoginScreen({ notice }: { notice?: string }) {
  const { signIn } = useSession();
  const { t } = useI18n();
  const insets = useSafeAreaInsets();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loginDone, setLoginDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [focused, setFocused] = useState<'username' | 'password' | null>(null);
  const passwordRef = useRef<any>(null);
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
      await signIn(username, password, () => setLoginDone(true));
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

  const [signupError, setSignupError] = useState<string | null>(null);

  // Prakash 27 Dec raat: button dabane par kuch nahi hota tha aur
  // error bhi nahi dikhta tha (error box card ke upar hai, nazar
  // wahan jati hi nahi). Ab pehle canOpenURL se jaanch, phir
  // openURL; fail ho to asal wajah button ke theek neeche dikhegi,
  // URL ke saath — chup nahi rahega.
  const openSignup = async () => {
    setSignupError(null);
    try {
      const supported = await Linking.canOpenURL(SIGNUP_URL);
      if (!supported) throw new Error('browser nahi khula');
      await Linking.openURL(SIGNUP_URL);
    } catch (e) {
      console.warn('[login] signup open fail', SIGNUP_URL, e);
      setSignupError(`${t('login.network')} (${SIGNUP_URL})`);
      void playSound('error');
    }
  };

  return (
    <KeyboardAvoidingView
      style={styles.root}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      {/* Web body.no-nav gradient background ka native roop:
          halki neeli roshni upar dono taraf, neeche #EFF6FF. */}
      <View style={styles.bgGlowLeft} pointerEvents="none" />
      <View style={styles.bgGlowRight} pointerEvents="none" />
      <ScrollView
        contentContainerStyle={[
          styles.content,
          { paddingTop: insets.top + 24, paddingBottom: insets.bottom + 24 },
        ]}
        keyboardShouldPersistTaps="handled"
      >
        {/* Web .login-card: safed card, radius 20, fxSlide animation */}
        <FxSlide style={styles.cardWrap}>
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
              </LinearGradient>
              <Text style={styles.title} accessibilityRole="header">
                {t('login.title')}
              </Text>
              <Text style={styles.sub}>{t('login.sub')}</Text>
            </View>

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
                <Text style={styles.errorText}>{error}</Text>
              </Animated.View>
            ) : null}

            <Text style={styles.label}>{t('login.username')}</Text>
            <View style={[styles.field, focused === 'username' && styles.fieldFocus]}>
              <Ionicons name="person-outline" size={19} color={WEB.muted} />
              <TextInput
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
                editable={!busy}
                accessibilityLabel={t('login.username')}
              />
            </View>

            <Text style={styles.label}>{t('login.password')}</Text>
            <View style={[styles.field, focused === 'password' && styles.fieldFocus]}>
              <Ionicons name="lock-closed-outline" size={19} color={WEB.muted} />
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
                editable={!busy}
                accessibilityLabel={t('login.password')}
              />
              <Pressable
                onPress={() => setShowPassword((v) => !v)}
                accessibilityRole="button"
                accessibilityLabel={
                  showPassword ? t('login.hide_password') : t('login.show_password')
                }
                accessibilityState={{ selected: showPassword }}
                hitSlop={6}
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
            <Text style={styles.fieldHint}>{t('login.remember_app_hint')}</Text>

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
              </FxButton>
            </View>

            {/* Web .login-hint */}
            <Text style={styles.hint}>{t('login.hint')}</Text>

            {/* Web .login-divider + .login-alt + signup ghost button */}
            <View style={styles.divider} />
            <Text style={styles.alt}>{t('login.new_here')}</Text>
            <Pressable
              onPress={openSignup}
              accessibilityRole="link"
              accessibilityLabel={t('login.signup_link')}
              style={({ pressed }) => [styles.signupBtn, pressed && styles.signupPressed]}
            >
              <Text style={styles.signupText}>{t('login.signup_link')}</Text>
            </Pressable>
            {signupError ? (
              <Text style={styles.signupError} accessibilityRole="alert">
                {signupError}
              </Text>
            ) : null}
          </View>
        </FxSlide>

        {/* Web .login-foot: card ke neeche, beech me */}
        <Text style={styles.foot}>{t('login.footer')}</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  // Web body.no-nav: linear-gradient(160deg, #E0F2FE, #F5FAFF, #EFF6FF)
  root: { flex: 1, backgroundColor: '#EFF6FF', overflow: 'hidden' },
  bgGlowLeft: {
    position: 'absolute',
    top: -190,
    left: -170,
    width: 420,
    height: 420,
    borderRadius: 210,
    backgroundColor: 'rgba(56,189,248,0.20)',
  },
  bgGlowRight: {
    position: 'absolute',
    top: -150,
    right: -180,
    width: 400,
    height: 400,
    borderRadius: 200,
    backgroundColor: 'rgba(29,127,224,0.14)',
  },
  // Web .container padding 16 + .login beech me (justify center)
  content: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingHorizontal: 16,
  },
  cardWrap: { width: '100%', maxWidth: 420, alignSelf: 'center' },
  // Web .login-card
  card: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 20,
    paddingTop: 28,
    paddingHorizontal: 24,
    paddingBottom: 24,
    shadowColor: '#111114',
    shadowOpacity: 0.09,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 12 },
    elevation: 6,
  },
  // Web .login-brand
  brand: { alignItems: 'center', marginBottom: 22 },
  // Web .login-mark: 56x56, radius 16, margin 0 auto 14,
  // gradient 135deg #1D7FE0 -> #1668C4, shadow brand .32
  mark: {
    width: 56,
    height: 56,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 14,
    shadowColor: colors.brand,
    shadowOpacity: 0.32,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 10 },
    elevation: 6,
  },
  markText: {
    color: '#fff',
    fontFamily: fonts.bodyBold,
    fontSize: 20,
    letterSpacing: 0.4,
  },
  // Web .login-brand h1: Playfair 26, margin 0 0 4
  title: {
    fontFamily: fonts.heading,
    fontSize: 26,
    color: colors.brandInk,
    textAlign: 'center',
    marginBottom: 4,
  },
  // Web .login-sub: 13.5, weight 500, muted
  sub: {
    fontFamily: fonts.bodyMedium,
    fontSize: 13.5,
    color: WEB.muted,
    textAlign: 'center',
  },
  // Web .login-info
  info: {
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 10,
    paddingVertical: 9,
    paddingHorizontal: 12,
    marginBottom: 16,
  },
  infoText: { fontFamily: fonts.bodySemi, fontSize: 13, color: colors.brandInk },
  // Web .field-error
  errorBox: {
    backgroundColor: WEB.badBg,
    borderRadius: 10,
    paddingVertical: 9,
    paddingHorizontal: 12,
    marginBottom: 16,
  },
  errorText: { fontFamily: fonts.bodySemi, fontSize: 13, color: WEB.bad },
  // Web .field span: 13, weight 700, ink-2, margin-bottom 7
  label: {
    fontFamily: fonts.bodyBold,
    fontSize: 13,
    color: colors.ink2,
    marginBottom: 7,
  },
  // Web .login .field margin-bottom 16; input: 1.5 border
  // line-strong, radius 12, min-height 52, icon left 14, bg #FBFDFF
  field: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: WEB.fieldBg,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    minHeight: 52,
    paddingLeft: 14,
    paddingRight: 8,
    marginBottom: 16,
  },
  // Web .login input:focus: 2px brand outline
  fieldFocus: { borderColor: colors.brand, backgroundColor: '#fff' },
  input: {
    flex: 1,
    fontFamily: fonts.body,
    fontSize: 16,
    color: colors.ink2,
    paddingVertical: 13,
  },
  // Web .eye-btn: min 44x44, icon 20
  eyeBtn: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  // Web .login .remember-row: min-height 44, padding 4 2, gap 9
  rememberRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    minHeight: 44,
    paddingHorizontal: 2,
    paddingVertical: 4,
  },
  // Web checkbox ticked: 20x20, radius 6, brand bg, safed tick
  checkbox: {
    width: 20,
    height: 20,
    borderRadius: 6,
    backgroundColor: colors.brand,
    borderWidth: 1.5,
    borderColor: colors.brand,
    alignItems: 'center',
    justifyContent: 'center',
  },
  rememberText: {
    flex: 1,
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    color: colors.ink2,
  },
  // Web .field-hint: 12.5, weight 600, muted, margin-top 4
  fieldHint: {
    fontFamily: fonts.bodySemi,
    fontSize: 12.5,
    color: WEB.muted,
    marginTop: 4,
    marginBottom: 18,
  },
  // Web .login .btn-primary: min-height 52, font 16, radius 14
  btnShadow: {
    borderRadius: 14,
    shadowColor: colors.brand,
    shadowOpacity: 0.3,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 4 },
    elevation: 4,
  },
  btn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    borderRadius: 14,
    minHeight: 52,
    paddingVertical: 12,
    paddingHorizontal: 20,
  },
  btnText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#fff' },
  // Success: web --ok gehra hara, soft --ok-bg par (FxButton)
  btnTextSuccess: { color: '#15803D' },
  // Web .login-hint: center, 12.5, line-height 1.55, margin 16 4 0
  hint: {
    fontFamily: fonts.bodyMedium,
    fontSize: 12.5,
    lineHeight: 19.5,
    color: WEB.muted,
    textAlign: 'center',
    marginTop: 16,
    marginHorizontal: 4,
  },
  // Web .login-divider: margin 20 0 16, 1px line
  divider: {
    height: 1,
    backgroundColor: colors.line,
    marginTop: 20,
    marginBottom: 16,
  },
  // Web .login-alt: center, 13.5, weight 600, muted, margin-bottom 10
  alt: {
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    color: WEB.muted,
    textAlign: 'center',
    marginBottom: 10,
  },
  // Web .btn-ghost.login-signup: safed, 1.5 brand-line border,
  // radius 14, min-height 50, text brand-deep bold 14.5
  signupBtn: {
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.line,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 12,
    paddingHorizontal: 12,
  },
  signupPressed: { backgroundColor: colors.bg, transform: [{ scale: 0.98 }] },
  signupText: {
    fontFamily: fonts.bodyBold,
    fontSize: 14.5,
    color: colors.brandDeep,
  },
  signupError: {
    fontFamily: fonts.bodySemi,
    fontSize: 12.5,
    lineHeight: 18,
    color: WEB.bad,
    textAlign: 'center',
    marginTop: 10,
  },
  // Web .login-foot: center, 12, weight 600, faint, margin-top 18
  foot: {
    fontFamily: fonts.bodySemi,
    fontSize: 12,
    color: WEB.faint,
    textAlign: 'center',
    marginTop: 18,
  },
});
