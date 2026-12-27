// Signup screen — "Start a new setup" ab app ke ANDAR hi khulta hai,
// website redirect band (Prakash, 27 Dec 2026).
// Design LoginScreen jaisa hi hai (wahi card, rang, button), aur
// field/order/hint web ke asal source se match hai:
//   app/templates/signup.html — business name, username (+hint),
//                               password (+hint, eye), password
//                               dobara (eye, mismatch error),
//                               submit, neeche have-account login link
//   app/i18n.py               — signup.* shabd (English default,
//                               Hinglish/Hindi bhi)
// Validation client par bhi web wali hai: business name zaroori,
// username 3-32 [A-Za-z0-9_.-], password kam se kam 8, dono
// password ek jaise — galti usi field ke neeche saaf dikhti hai.
// Server error me asal wajah: username_taken username ke neeche,
// validation ka backend message upar wale error box me.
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

import { ApiError } from '../api/client';
import { useSession } from '../auth/session';
import { FxButton } from '../components/FxButton';
import { FxSlide } from '../components/fx';
import { useI18n } from '../i18n';
import { playSound } from '../sound';
import { colors, fonts } from '../theme';

// LoginScreen wale hi web token (dashboard.css final rang).
const WEB = {
  muted: '#45698C', // --muted
  faint: '#4D6F8F', // --faint
  bad: '#DC2626', // --bad
  badBg: '#FDECEC', // --bad-bg
  fieldBg: '#FBFDFF', // .field input background
} as const;

type FieldKey = 'business' | 'username' | 'password' | 'password2';
type FieldErrors = Partial<Record<FieldKey, string>>;

// Web username niyam: 3-32 akshar, sirf angrezi akshar, number, _ . -
const USERNAME_RE = /^[A-Za-z0-9_.-]{3,32}$/;

export function SignupScreen({ onBack }: { onBack: () => void }) {
  const { signUp } = useSession();
  const { t } = useI18n();
  const insets = useSafeAreaInsets();
  const [businessName, setBusinessName] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [password2, setPassword2] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showPassword2, setShowPassword2] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [focused, setFocused] = useState<FieldKey | null>(null);
  const usernameRef = useRef<any>(null);
  const passwordRef = useRef<any>(null);
  const password2Ref = useRef<any>(null);
  const shake = useRef(new Animated.Value(0)).current;

  // Web .shake: shakeX 280ms ease, 2 baar, ±6px (LoginScreen jaisa).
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

  const clearFieldError = (key: FieldKey) =>
    setFieldErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });

  // Client validation web wali — har galti usi field ke neeche.
  const validate = (): FieldErrors => {
    const errs: FieldErrors = {};
    if (!businessName.trim()) errs.business = t('signup.err_business_required');
    if (!USERNAME_RE.test(username.trim()))
      errs.username = t('signup.err_username_invalid');
    if (password.length < 8) errs.password = t('signup.err_password_short');
    if (password2 !== password) errs.password2 = t('signup.password_mismatch');
    return errs;
  };

  const submit = async () => {
    if (busy) return;
    const errs = validate();
    if (Object.keys(errs).length > 0) {
      setFieldErrors(errs);
      setError(null);
      void playSound('error');
      runShake();
      return;
    }
    setBusy(true);
    setDone(false);
    setError(null);
    setFieldErrors({});
    try {
      // Tick wala success sirf tab, jab signup asal me safal ho jaye.
      // Safal hote hi session set ho jata hai — seedha app ke andar,
      // pehli baar Review setup khulta hai (App.tsx Shell).
      await signUp(businessName, username, password, password2, () =>
        setDone(true),
      );
      setPassword('');
      setPassword2('');
      void playSound('success');
    } catch (e) {
      void playSound('error');
      runShake();
      if (e instanceof ApiError) {
        switch (e.code) {
          case 'username_taken':
            // Asal wajah usi field ke neeche, apni bhasha me.
            setFieldErrors({ username: t('signup.err_username_taken') });
            break;
          case 'validation':
          case 'validation_error':
            // Backend ka message hi asal wajah hai — wahi dikhao.
            setError(e.message);
            break;
          case 'rate_limited':
            setError(t('login.rate_limited').replace('{minutes}', '15'));
            break;
          case 'network_error':
            setError(t('login.network'));
            break;
          default:
            setError(t('login.server_error'));
        }
      } else {
        setError(t('login.server_error'));
      }
    } finally {
      setBusy(false);
    }
  };

  const fieldError = (key: FieldKey) =>
    fieldErrors[key] ? (
      <Text style={styles.fieldError} accessibilityRole="alert">
        {fieldErrors[key]}
      </Text>
    ) : (
      // Galti na ho to wahi jagah khaali — field ki doori Login
      // jaisi (16) bani rahe, layout uchhle nahi.
      <View style={styles.fieldSpacer} />
    );

  const eyeButton = (shown: boolean, toggle: () => void) => (
    <Pressable
      onPress={toggle}
      accessibilityRole="button"
      accessibilityLabel={shown ? t('login.hide_password') : t('login.show_password')}
      accessibilityState={{ selected: shown }}
      hitSlop={6}
      style={styles.eyeBtn}
    >
      <Ionicons
        name={shown ? 'eye-off-outline' : 'eye-outline'}
        size={20}
        color={shown ? colors.brandInk : WEB.muted}
      />
    </Pressable>
  );

  return (
    <KeyboardAvoidingView
      style={styles.root}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      {/* LoginScreen wala hi gradient background. */}
      <View style={styles.bgGlowLeft} pointerEvents="none" />
      <View style={styles.bgGlowRight} pointerEvents="none" />
      <ScrollView
        contentContainerStyle={[
          styles.content,
          { paddingTop: insets.top + 24, paddingBottom: insets.bottom + 24 },
        ]}
        keyboardShouldPersistTaps="handled"
      >
        <FxSlide style={styles.cardWrap}>
          {/* Back — login par wapas (phone ka back button bhi yahi
              karta hai, App.tsx Gate me laga hai). */}
          <Pressable
            onPress={onBack}
            disabled={busy}
            accessibilityRole="button"
            accessibilityLabel={t('signup.login_link')}
            hitSlop={8}
            style={({ pressed }) => [styles.backBtn, pressed && styles.backPressed]}
          >
            <Ionicons name="arrow-back" size={20} color={colors.brandDeep} />
            <Text style={styles.backText}>{t('signup.login_link')}</Text>
          </Pressable>

          <View style={styles.card}>
            {/* Web .login-brand: beech me mark, heading, sub-line */}
            <View style={styles.brand}>
              <LinearGradient
                colors={['#1D7FE0', '#1668C4']}
                start={{ x: 0, y: 0 }}
                end={{ x: 1, y: 1 }}
                style={styles.mark}
              >
                <Text style={styles.markText}>AI</Text>
              </LinearGradient>
              <Text style={styles.title} accessibilityRole="header">
                {t('signup.title')}
              </Text>
              <Text style={styles.sub}>{t('login.sub')}</Text>
            </View>

            {error ? (
              <Animated.View
                style={[styles.errorBox, { transform: [{ translateX: shake }] }]}
                accessibilityRole="alert"
              >
                <Text style={styles.errorText}>{error}</Text>
              </Animated.View>
            ) : null}

            <Text style={styles.label}>{t('signup.business_name')}</Text>
            <View
              style={[
                styles.field,
                focused === 'business' && styles.fieldFocus,
                fieldErrors.business ? styles.fieldBad : null,
              ]}
            >
              <Ionicons name="storefront-outline" size={19} color={WEB.muted} />
              <TextInput
                style={styles.input}
                value={businessName}
                onChangeText={(v) => {
                  setBusinessName(v);
                  clearFieldError('business');
                }}
                placeholder={t('signup.business_name_ph')}
                placeholderTextColor={WEB.faint}
                autoCapitalize="words"
                autoCorrect={false}
                autoComplete="organization"
                textContentType="organizationName"
                returnKeyType="next"
                onSubmitEditing={() => usernameRef.current?.focus()}
                onFocus={() => setFocused('business')}
                onBlur={() => setFocused(null)}
                editable={!busy}
                accessibilityLabel={t('signup.business_name')}
              />
            </View>
            {fieldError('business')}

            <Text style={styles.label}>{t('login.username')}</Text>
            <View
              style={[
                styles.field,
                focused === 'username' && styles.fieldFocus,
                fieldErrors.username ? styles.fieldBad : null,
              ]}
            >
              <Ionicons name="person-outline" size={19} color={WEB.muted} />
              <TextInput
                ref={usernameRef}
                style={styles.input}
                value={username}
                onChangeText={(v) => {
                  setUsername(v);
                  clearFieldError('username');
                }}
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
            {fieldErrors.username ? (
              fieldError('username')
            ) : (
              <Text style={styles.fieldHint}>{t('signup.username_hint')}</Text>
            )}

            <Text style={styles.label}>{t('login.password')}</Text>
            <View
              style={[
                styles.field,
                focused === 'password' && styles.fieldFocus,
                fieldErrors.password ? styles.fieldBad : null,
              ]}
            >
              <Ionicons name="lock-closed-outline" size={19} color={WEB.muted} />
              <TextInput
                ref={passwordRef}
                style={styles.input}
                value={password}
                onChangeText={(v) => {
                  setPassword(v);
                  clearFieldError('password');
                  if (password2 && v === password2) clearFieldError('password2');
                }}
                placeholder={t('signup.password_ph')}
                placeholderTextColor={WEB.faint}
                secureTextEntry={!showPassword}
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="new-password"
                textContentType="newPassword"
                returnKeyType="next"
                onSubmitEditing={() => password2Ref.current?.focus()}
                onFocus={() => setFocused('password')}
                onBlur={() => setFocused(null)}
                editable={!busy}
                accessibilityLabel={t('login.password')}
              />
              {eyeButton(showPassword, () => setShowPassword((v) => !v))}
            </View>
            {fieldErrors.password ? (
              fieldError('password')
            ) : (
              <Text style={styles.fieldHint}>{t('signup.password_hint')}</Text>
            )}

            <Text style={styles.label}>{t('signup.password2')}</Text>
            <View
              style={[
                styles.field,
                focused === 'password2' && styles.fieldFocus,
                fieldErrors.password2 ? styles.fieldBad : null,
              ]}
            >
              <Ionicons name="lock-closed-outline" size={19} color={WEB.muted} />
              <TextInput
                ref={password2Ref}
                style={styles.input}
                value={password2}
                onChangeText={(v) => {
                  setPassword2(v);
                  // Web data-match jaisa: dono bhare hon aur alag
                  // hon to mismatch wahi dikhe, milte hi saaf.
                  if (v && password && v !== password && v.length >= password.length) {
                    setFieldErrors((prev) => ({
                      ...prev,
                      password2: t('signup.password_mismatch'),
                    }));
                  } else {
                    clearFieldError('password2');
                  }
                }}
                placeholder={t('signup.password2_ph')}
                placeholderTextColor={WEB.faint}
                secureTextEntry={!showPassword2}
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="new-password"
                textContentType="newPassword"
                returnKeyType="go"
                onSubmitEditing={submit}
                onFocus={() => setFocused('password2')}
                onBlur={() => setFocused(null)}
                editable={!busy}
                accessibilityLabel={t('signup.password2')}
              />
              {eyeButton(showPassword2, () => setShowPassword2((v) => !v))}
            </View>
            {fieldError('password2')}

            {/* Login wala hi Confirm/Success Transition button —
                chalte waqt progress fill, asal safalta par tick. */}
            <View style={styles.btnShadow}>
              <FxButton
                variant="liquid"
                state={done ? 'success' : busy ? 'busy' : 'idle'}
                onPress={submit}
                disabled={busy}
                accessibilityLabel={t('signup.submit')}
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
                    <Text style={styles.btnText}>{t('signup.loading')}</Text>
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
                <Text style={styles.btnText}>{t('signup.submit')}</Text>
              </FxButton>
            </View>

            {/* Web .login-alt: pehle se account hai? Login karo */}
            <View style={styles.altRow}>
              <Text style={styles.alt}>{t('signup.have_account')} </Text>
              <Pressable
                onPress={onBack}
                disabled={busy}
                accessibilityRole="link"
                accessibilityLabel={t('signup.login_link')}
                hitSlop={6}
              >
                <Text style={styles.altLink}>{t('signup.login_link')}</Text>
              </Pressable>
            </View>
          </View>
        </FxSlide>

        {/* Web .login-foot: card ke neeche, beech me */}
        <Text style={styles.foot}>{t('login.footer')}</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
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
  content: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingHorizontal: 16,
  },
  cardWrap: { width: '100%', maxWidth: 420, alignSelf: 'center' },
  backBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    alignSelf: 'flex-start',
    minHeight: 44,
    paddingHorizontal: 6,
    marginBottom: 6,
  },
  backPressed: { opacity: 0.6 },
  backText: {
    fontFamily: fonts.bodyBold,
    fontSize: 14.5,
    color: colors.brandDeep,
  },
  // Web .login-card (LoginScreen jaisa)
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
  brand: { alignItems: 'center', marginBottom: 22 },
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
  title: {
    fontFamily: fonts.heading,
    fontSize: 26,
    color: colors.brandInk,
    textAlign: 'center',
    marginBottom: 4,
  },
  sub: {
    fontFamily: fonts.bodyMedium,
    fontSize: 13.5,
    color: WEB.muted,
    textAlign: 'center',
  },
  // Web .field-error (upar wala box)
  errorBox: {
    backgroundColor: WEB.badBg,
    borderRadius: 10,
    paddingVertical: 9,
    paddingHorizontal: 12,
    marginBottom: 16,
  },
  errorText: { fontFamily: fonts.bodySemi, fontSize: 13, color: WEB.bad },
  // Web .field span: 13, weight 700 — important shabd bold
  label: {
    fontFamily: fonts.bodyBold,
    fontSize: 13,
    color: colors.ink2,
    marginBottom: 7,
  },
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
    marginBottom: 6,
  },
  fieldSpacer: { height: 10 },
  fieldFocus: { borderColor: colors.brand, backgroundColor: '#fff' },
  fieldBad: { borderColor: WEB.bad },
  input: {
    flex: 1,
    fontFamily: fonts.body,
    fontSize: 16,
    color: colors.ink2,
    paddingVertical: 13,
  },
  eyeBtn: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  // Web .field-hint: 12.5, weight 600, muted
  fieldHint: {
    fontFamily: fonts.bodySemi,
    fontSize: 12.5,
    color: WEB.muted,
    marginBottom: 14,
    paddingHorizontal: 2,
  },
  // Field ke neeche wali galti — saaf laal, bold-ish
  fieldError: {
    fontFamily: fonts.bodySemi,
    fontSize: 12.5,
    lineHeight: 18,
    color: WEB.bad,
    marginBottom: 14,
    paddingHorizontal: 2,
  },
  btnShadow: {
    borderRadius: 14,
    shadowColor: colors.brand,
    shadowOpacity: 0.3,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 4 },
    elevation: 4,
    marginTop: 6,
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
  btnTextSuccess: { color: '#15803D' },
  // Web .login-alt
  altRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    flexWrap: 'wrap',
    marginTop: 18,
  },
  alt: {
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    color: WEB.muted,
  },
  altLink: {
    fontFamily: fonts.bodyBold,
    fontSize: 13.5,
    color: colors.brandDeep,
  },
  foot: {
    fontFamily: fonts.bodySemi,
    fontSize: 12,
    color: WEB.faint,
    textAlign: 'center',
    marginTop: 18,
  },
});
