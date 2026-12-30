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
import { useEffect, useRef, useState } from 'react';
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
import {
  clearDraft,
  loadDraft,
  saveDraft,
  useUnsavedBackGuard,
} from '../draftStore';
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
  const businessRef = useRef<any>(null);
  const usernameRef = useRef<any>(null);
  const passwordRef = useRef<any>(null);
  const password2Ref = useRef<any>(null);
  const shake = useRef(new Animated.Value(0)).current;
  // Audit3-D draft: business naam + username app band hone par
  // bhi bache (7 din). Password draft me kabhi nahi jata
  // (draftStore naam se hi rokta hai).
  const draftLoaded = useRef(false);
  useEffect(() => {
    void loadDraft<{ businessName?: string; username?: string }>(
      'signup',
    ).then((d) => {
      if (d?.businessName) setBusinessName(d.businessName);
      if (d?.username) setUsername(d.username);
      draftLoaded.current = true;
    });
  }, []);
  useEffect(() => {
    if (!draftLoaded.current) return;
    void saveDraft('signup', { businessName, username });
  }, [businessName, username]);
  useUnsavedBackGuard(
    !done && (!!businessName.trim() || !!username.trim()),
    {
      title: t('unsaved.title'),
      body: t('unsaved.body'),
      stay: t('unsaved.stay'),
      leave: t('unsaved.leave'),
    },
    onBack,
  );
  // Form kitna bhara — upar wale progress segments asal haalat dikhate hain.
  const filled =
    (businessName.trim() ? 1 : 0) +
    (USERNAME_RE.test(username.trim()) ? 1 : 0) +
    (password.length >= 8 ? 1 : 0) +
    (password2 && password2 === password ? 1 : 0);
  // Password taakat: lambai + variety (number/bada akshar/nishan).
  const strength = !password
    ? 0
    : Math.min(
        4,
        (password.length >= 8 ? 1 : 0) +
          (password.length >= 12 ? 1 : 0) +
          (/[0-9]/.test(password) ? 1 : 0) +
          (/[A-Z]/.test(password) || /[^A-Za-z0-9]/.test(password) ? 1 : 0),
      );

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
      await signUp(businessName.trim(), username.trim(), password, password2, () =>
        setDone(true),
      );
      setPassword('');
      setPassword2('');
      void clearDraft('signup');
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
            { const m = /\d+/.exec(e.message ?? '');
              setError(m ? t('login.rate_limited').replace('{minutes}', m[0]) : t('audit.err_rate')); }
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
      <View style={styles.fieldErrorRow}>
        <Ionicons name="alert-circle" size={15} color={WEB.bad} />
        <Text style={styles.fieldError} accessibilityRole="alert">
          {fieldErrors[key]}
        </Text>
      </View>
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
      hitSlop={10}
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
      behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
    >
      {/* LoginScreen wala hi gradient background. */}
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
        <View style={styles.cardWrap}>
          {/* Back — login par wapas (phone ka back button bhi yahi
              karta hai, App.tsx Gate me laga hai). */}
          <Pressable
            onPress={onBack}
            disabled={busy}
            accessibilityRole="button"
            accessibilityLabel={t('signup.login_link')}
            hitSlop={10}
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
                <View style={styles.markBadge}>
                  <Ionicons name="sparkles" size={11} color="#fff" />
                </View>
              </LinearGradient>
              <Text style={styles.title} accessibilityRole="header">
                {t('signup.title')}
              </Text>
              <Text style={styles.sub}>{t('login.sub')}</Text>
              <View style={styles.progressRow} accessibilityElementsHidden>
                {[0, 1, 2, 3].map((i) => (
                  <View
                    key={i}
                    style={[styles.progressSeg, i < filled && styles.progressSegOn]}
                  />
                ))}
              </View>
            </View>

            {error ? (
              <Animated.View
                style={[styles.errorBox, { transform: [{ translateX: shake }] }]}
                accessibilityRole="alert"
              >
                <Ionicons name="alert-circle" size={18} color={WEB.bad} />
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
              onTouchStart={() => { if (focused !== 'business') businessRef.current?.focus(); }}
            >
              <View style={styles.iconTile} pointerEvents="none"><Ionicons name="storefront-outline" size={18} color={colors.brandDeep} /></View>
              <TextInput
                ref={businessRef}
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
              onTouchStart={() => { if (focused !== 'username') usernameRef.current?.focus(); }}
            >
              <View style={styles.iconTile} pointerEvents="none"><Ionicons name="person-outline" size={18} color={colors.brandDeep} /></View>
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
                accessibilityLabel={t('login.username')}
              />
              {USERNAME_RE.test(username.trim()) ? (
                <Ionicons name="checkmark-circle" size={20} color="#15803D" />
              ) : null}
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
              onTouchStart={() => { if (focused !== 'password') passwordRef.current?.focus(); }}
            >
              <View style={styles.iconTile} pointerEvents="none"><Ionicons name="lock-closed-outline" size={18} color={colors.brandDeep} /></View>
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
                accessibilityLabel={t('login.password')}
              />
              {eyeButton(showPassword, () => setShowPassword((v) => !v))}
            </View>
            {fieldErrors.password ? (
              fieldError('password')
            ) : password ? (
              <View style={styles.strengthRow} accessibilityElementsHidden>
                {[0, 1, 2, 3].map((i) => (
                  <View
                    key={i}
                    style={[
                      styles.strengthSeg,
                      i < strength &&
                        (strength <= 1
                          ? styles.strengthWeak
                          : strength === 2
                            ? styles.strengthMid
                            : styles.strengthStrong),
                    ]}
                  />
                ))}
              </View>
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
              onTouchStart={() => { if (focused !== 'password2') password2Ref.current?.focus(); }}
            >
              <View style={styles.iconTile} pointerEvents="none"><Ionicons name="lock-closed-outline" size={18} color={colors.brandDeep} /></View>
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
                accessibilityLabel={t('signup.password2')}
              />
              {password2 && password2 === password ? (
                <Ionicons name="checkmark-circle" size={20} color="#15803D" />
              ) : null}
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
                <Ionicons name="arrow-forward" size={18} color="#fff" />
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
                hitSlop={10}
              >
                <Text style={styles.altLink}>{t('signup.login_link')}</Text>
              </Pressable>
            </View>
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
    flexDirection: 'row', alignItems: 'center', gap: 10,
    backgroundColor: '#F8FBFF',
    borderWidth: 1.5, borderColor: colors.line,
    borderRadius: 16, minHeight: 57,
    paddingLeft: 9, paddingRight: 10, marginBottom: 6,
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
    flex: 1, minHeight: 48, fontFamily: fonts.bodyMedium, fontSize: 15.5,
    color: colors.ink2, paddingVertical: 10, includeFontPadding: false,
    textAlignVertical: 'center',
  },
  eyeBtn: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  fieldHint: {
    fontFamily: fonts.bodyMedium, fontSize: 12.5, lineHeight: 17,
    color: WEB.muted, marginBottom: 16, marginLeft: 4,
  },
  btnShadow: {
    borderRadius: 16, shadowColor: colors.brand, shadowOpacity: 0.34,
    shadowRadius: 16, shadowOffset: { width: 0, height: 6 }, elevation: 5, marginTop: 8,
  },
  btn: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 9,
    borderRadius: 16, minHeight: 57, paddingVertical: 14, paddingHorizontal: 20,
  },
  btnText: { fontFamily: fonts.bodyBold, fontSize: 16.5, letterSpacing: 0.2, color: '#fff' },
  btnTextSuccess: { color: '#15803D' },
  foot: {
    fontFamily: fonts.bodySemi, fontSize: 12, color: WEB.faint,
    textAlign: 'center', marginTop: 20,
  },

  backBtn: {
    flexDirection: 'row', alignItems: 'center', gap: 5, alignSelf: 'flex-start',
    minHeight: 42, paddingHorizontal: 14, marginBottom: 14,
    backgroundColor: 'rgba(255,255,255,0.85)',
    borderWidth: 1, borderColor: colors.line, borderRadius: 999,
    shadowColor: '#14509E', shadowOpacity: 0.08, shadowRadius: 8,
    shadowOffset: { width: 0, height: 2 }, elevation: 2,
  },
  backPressed: { opacity: 0.65, transform: [{ scale: 0.97 }] },
  backText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  progressRow: { flexDirection: 'row', gap: 6, marginTop: 18, width: 168 },
  progressSeg: { flex: 1, height: 5, borderRadius: 3, backgroundColor: colors.line },
  progressSegOn: { backgroundColor: colors.brand },
  fieldBad: { borderColor: WEB.bad, backgroundColor: '#FFF9F9' },
  fieldSpacer: { height: 12 },
  fieldErrorRow: {
    flexDirection: 'row', alignItems: 'flex-start', gap: 5,
    marginBottom: 16, marginLeft: 4,
  },
  fieldError: {
    flex: 1, fontFamily: fonts.bodySemi, fontSize: 12.5, lineHeight: 17, color: WEB.bad,
  },
  strengthRow: {
    flexDirection: 'row', gap: 6, marginTop: 2, marginBottom: 21, marginLeft: 4,
  },
  strengthSeg: { width: 44, height: 5, borderRadius: 3, backgroundColor: colors.line },
  strengthWeak: { backgroundColor: '#DC2626' },
  strengthMid: { backgroundColor: '#F59E0B' },
  strengthStrong: { backgroundColor: '#15803D' },
  altRow: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center',
    flexWrap: 'wrap', marginTop: 20, paddingTop: 18,
    borderTopWidth: 1, borderTopColor: colors.line,
  },
  alt: { fontFamily: fonts.bodyMedium, fontSize: 13.5, color: WEB.muted },
  altLink: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brandDeep },
});
