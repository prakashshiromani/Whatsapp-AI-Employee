// M7 Step 1 — Expo app ka dhacha.
// Bottom tabs web jaise: Home, Bookings, Approvals, Leads, More.
// Notifications neeche nahi — upar header me bell, web dashboard jaisa.
// Customers screen web par hai hi nahi, isliye yahan bhi nahi.
// Login Step 2 me, asal data Step 3 me cache ke saath aayega.
import {
  Inter_400Regular,
  Inter_500Medium,
  Inter_600SemiBold,
  Inter_700Bold,
  useFonts,
} from '@expo-google-fonts/inter';
import {
  PlayfairDisplay_600SemiBold,
  PlayfairDisplay_700Bold,
} from '@expo-google-fonts/playfair-display';
import { Ionicons } from '@expo/vector-icons';
import {
  createBottomTabNavigator,
  type BottomTabBarProps,
} from '@react-navigation/bottom-tabs';
import { NavigationContainer } from '@react-navigation/native';
import { useQuery } from '@tanstack/react-query';
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Animated,
  AppState,
  BackHandler,
  Keyboard,
  PanResponder,
  Pressable,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import {
  SafeAreaProvider,
  useSafeAreaInsets,
} from 'react-native-safe-area-context';

import { SessionProvider, useSession } from './src/auth/session';
import { api, flushOfflineQueue, type BookingItem } from './src/api/client';
import { persister, queryClient, queryKeys } from './src/cache/queryClient';
import { Gradient, GRADIENTS } from './src/components/Gradient';
import { BusinessLogo } from './src/components/BusinessLogo';
import { HelpBotLogo } from './src/components/HelpBotLogo';
import { AiPulseDot, FxPop, FxScreen } from './src/components/fx';
import { categoryWords, I18nProvider, useI18n } from './src/i18n';
import { todayInTz } from './src/components/DataUi';
import { LoginScreen } from './src/screens/LoginScreen';
import { SignupScreen } from './src/screens/SignupScreen';
import { ApprovalsScreen } from './src/screens/ApprovalsScreen';
import { BookingDetailScreen, BookingsScreen } from './src/screens/BookingsScreen';
import { HomeScreen } from './src/screens/HomeScreen';
import { DocumentsScreen } from './src/screens/more/DocumentsScreen';
import { EvalsScreen } from './src/screens/more/EvalsScreen';
import { HandoffsScreen } from './src/screens/more/HandoffsScreen';
import { HelpBotScreen } from './src/screens/more/HelpBotScreen';
import { ReportScreen } from './src/screens/more/ReportScreen';
import { SecurityScreen } from './src/screens/more/SecurityScreen';
import { ServicesScreen } from './src/screens/more/ServicesScreen';
import { SettingsScreen } from './src/screens/more/SettingsScreen';
import { SetupReviewScreen } from './src/screens/more/SetupReviewScreen';
import { TestChatScreen } from './src/screens/more/TestChatScreen';
import { LeadsScreen } from './src/screens/LeadsScreen';
import { MoreScreen, type MoreItem } from './src/screens/MoreScreen';
import { NotificationsScreen } from './src/screens/NotificationsScreen';
import { playSound } from './src/sound';
import {
  initialNotificationTap,
  registerPushToken,
  setAppBadge,
  setPushAllowed,
  showLocalNotification,
  unregisterPushToken,
  watchNotificationReceived,
  watchNotificationTap,
  watchPushTokenRoll,
  type PushTapData,
} from './src/push';
import { ToastProvider, useToast } from './src/components/Toast';
import { ErrorBoundary } from './src/components/ErrorBoundary';
import { installGlobalCrashLogger } from './src/crashLog';
import { colors, fonts } from './src/theme';

const Tab = createBottomTabNavigator();

type IconName = keyof typeof Ionicons.glyphMap;

// Web bottom-nav icon outline stroke wale hain (Lucide jaisi), bhare hue
// nahi. Leads web par log (people) icon hai, More hamburger lines.
// English me pehle tab ka naam web par 'Today' hai (nav.home).
const TAB_ICONS: Record<string, IconName> = {
  Home: 'home-outline',
  Bookings: 'calendar-outline',
  Approvals: 'checkmark-circle-outline',
  Leads: 'people-outline',
  More: 'menu',
};
const TAB_LABEL_KEYS: Record<string, string> = {
  Home: 'nav.home',
  Bookings: 'nav.bookings',
  Approvals: 'nav.approvals',
  Leads: 'nav.leads',
  More: 'nav.more',
};

// Gradient feel bina nayi dependency ke: icon brand aur accent ke beech
// ka ujla neela, label gehra brand neela, upar wali line teen rang ke
// tukdon me accent se brandDeep tak jaati hai — flat nahi lagta.
const ACTIVE_ICON = '#2296E8';

// Tab bar ki unchai (safe-area inset alag se judta hai). Andar wali
// screen (Settings/Notifications/More item) iske upar rukti hai, taaki
// bottom nav web ki tarah har page par dikhe.
const TAB_BAR_HEIGHT = 56;

// Ek tab — tap par lightning glow: upar se halki neeli roshni phalti hai,
// icon ke paas bijli bolt chamakta hai, icon halka pop hota hai, phir
// sab ghul jata hai. Gol half-circle/pill bilkul nahi, sound nahi.
function LightningTab({
  label,
  displayLabel,
  focused,
  onPress,
  onLongPress,
  badge,
  dot,
}: {
  label: string;
  displayLabel?: string;
  focused: boolean;
  onPress: () => void;
  onLongPress: () => void;
  badge?: number;
  dot?: boolean;
}) {
  const flash = useRef(new Animated.Value(0)).current;
  const pop = useRef(new Animated.Value(1)).current;
  const icon = TAB_ICONS[label];
  const { t } = useI18n();

  const strike = () => {
    flash.stopAnimation();
    pop.stopAnimation();
    flash.setValue(0);
    pop.setValue(1);
    Animated.parallel([
      Animated.sequence([
        Animated.timing(flash, {
          toValue: 1,
          duration: 70,
          useNativeDriver: true,
        }),
        Animated.timing(flash, {
          toValue: 0,
          duration: 340,
          useNativeDriver: true,
        }),
      ]),
      Animated.sequence([
        Animated.timing(pop, {
          toValue: 1.14,
          duration: 90,
          useNativeDriver: true,
        }),
        Animated.spring(pop, {
          toValue: 1,
          friction: 5,
          tension: 170,
          useNativeDriver: true,
        }),
      ]),
    ]).start();
  };

  return (
    <Pressable
      onPress={onPress}
      onLongPress={onLongPress}
      onPressIn={strike}
      accessibilityRole="tab"
      accessibilityLabel={displayLabel ?? t(TAB_LABEL_KEYS[label] ?? label)}
      accessibilityState={{ selected: focused }}
      style={styles.tab}
    >
      {/* Upar se phalti roshni — teen patli parat, neeche jaate hue halki */}
      <Animated.View
        pointerEvents="none"
        style={[styles.glowTop, { opacity: flash }]}
      />
      <Animated.View
        pointerEvents="none"
        style={[
          styles.glowMid,
          {
            opacity: flash.interpolate({
              inputRange: [0, 1],
              outputRange: [0, 0.55],
            }),
          },
        ]}
      />
      <Animated.View
        pointerEvents="none"
        style={[
          styles.glowLow,
          {
            opacity: flash.interpolate({
              inputRange: [0, 1],
              outputRange: [0, 0.3],
            }),
          },
        ]}
      />
      <Animated.View
        style={[styles.tabInner, { transform: [{ scale: pop }] }]}
      >
        <View>
          <Ionicons
            name={icon}
            size={22}
            color={focused ? ACTIVE_ICON : colors.faint}
          />
          {badge && badge > 0 ? (
            <View style={styles.tabBadge} pointerEvents="none">
              <Text style={styles.tabBadgeText}>
                {badge > 99 ? '99+' : badge}
              </Text>
            </View>
          ) : dot ? (
            <View style={styles.tabDot} pointerEvents="none" />
          ) : null}
          <Animated.View
            pointerEvents="none"
            style={[
              styles.flashBolt,
              {
                opacity: flash,
                transform: [
                  {
                    scale: flash.interpolate({
                      inputRange: [0, 1],
                      outputRange: [1.7, 1],
                    }),
                  },
                  { rotate: '-10deg' },
                ],
              },
            ]}
          >
            <Ionicons name="flash" size={15} color={colors.accent} />
          </Animated.View>
        </View>
        <Text
          style={[
            styles.tabLabel,
            { color: focused ? colors.brandDeep : colors.faint },
          ]}
        >
          {displayLabel ?? t(TAB_LABEL_KEYS[label] ?? label)}
        </Text>
      </Animated.View>
    </Pressable>
  );
}

// Tab bar — dusra design: safed bar, selected tab ke upar patli neeli
// line jo tab badalne par smooth slide karti hai, baaki tab grey.
function LightningTabBar({
  state,
  navigation,
  onTabPress,
  approvalsBadge,
  moreDot,
  bookingsLabel,
}: BottomTabBarProps & {
  onTabPress?: () => void;
  approvalsBadge?: number;
  moreDot?: boolean;
  bookingsLabel?: string;
}) {
  const insets = useSafeAreaInsets();
  const [barWidth, setBarWidth] = useState(0);
  const slide = useRef(new Animated.Value(0)).current;
  const tabCount = state.routes.length;
  const tabWidth = barWidth > 0 ? barWidth / tabCount : 0;

  useEffect(() => {
    if (tabWidth === 0) return;
    Animated.spring(slide, {
      toValue: state.index * tabWidth + tabWidth / 2 - 15,
      friction: 8,
      tension: 90,
      useNativeDriver: true,
    }).start();
  }, [state.index, tabWidth, slide]);

  return (
    <View
      style={[styles.tabBar, { paddingBottom: insets.bottom }]}
      onLayout={(e) => setBarWidth(e.nativeEvent.layout.width)}
    >
      {tabWidth > 0 && (
        <Animated.View
          pointerEvents="none"
          style={[styles.indicator, { transform: [{ translateX: slide }] }]}
        >
          <View style={[styles.indicatorSeg, { backgroundColor: colors.accent }]} />
          <View style={[styles.indicatorSeg, { backgroundColor: colors.brand }]} />
          <View style={[styles.indicatorSeg, { backgroundColor: colors.brandDeep }]} />
        </Animated.View>
      )}
      {state.routes.map((route, index) => {
        const focused = state.index === index;
        const onPress = () => {
          // Andar wali screen khuli ho to tab dabate hi band — web par
          // bottom nav har page se seedha dusre page le jata hai.
          onTabPress?.();
          const event = navigation.emit({
            type: 'tabPress',
            target: route.key,
            canPreventDefault: true,
          });
          if (!focused && !event.defaultPrevented) {
            // Tab switch par halka pop (Prakash ki ummeed); sound
            // toggle OFF ho to playSound khud chup rehta hai.
            void playSound('pop');
            navigation.navigate(route.name, route.params);
          }
        };
        const onLongPress = () =>
          navigation.emit({ type: 'tabLongPress', target: route.key });
        return (
          <LightningTab
            key={route.key}
            label={route.name}
            displayLabel={route.name === 'Bookings' ? bookingsLabel : undefined}
            focused={focused}
            onPress={onPress}
            onLongPress={onLongPress}
            badge={route.name === 'Approvals' ? approvalsBadge : undefined}
            dot={route.name === 'More' ? moreDot : undefined}
          />
        );
      })}
    </View>
  );
}

type MoreKey =
  | 'helpbot' | 'handoffs' | 'services' | 'documents' | 'report' | 'evals'
  | 'security' | 'testchat' | 'settings' | 'setup';
const MORE_TITLE_KEYS: Record<MoreKey, string> = {
  helpbot: 'help.title',
  handoffs: 'more.handoffs',
  services: 'nav.services',
  documents: 'more.documents',
  report: 'more.report',
  evals: 'more.evals',
  security: 'more.security',
  testchat: 'more.test_chat',
  settings: 'more.settings',
  setup: 'more.setup_again',
};
type Detail =
  | { kind: 'more'; titleKey: string; moreKey: MoreKey }
  | { kind: 'notifications'; titleKey: string }
  | { kind: 'booking'; titleKey: string; bookingId: number };

installGlobalCrashLogger();

export default function App() {
  const [fontsLoaded, fontError] = useFonts({
    Inter_400Regular,
    Inter_500Medium,
    Inter_600SemiBold,
    Inter_700Bold,
    PlayfairDisplay_600SemiBold,
    PlayfairDisplay_700Bold,
  });

  // Font load fail ho to infinite loading nahi (audit medium) —
  // system font ke saath app khulega.
  if (!fontsLoaded && !fontError) {
    return (
      <View style={styles.loading}>
        <ActivityIndicator color={colors.brand} />
      </View>
    );
  }

  return (
    <SafeAreaProvider>
      <PersistQueryClientProvider
        client={queryClient}
        persistOptions={{ persister, maxAge: 24 * 60 * 60 * 1000 }}
      >
        <I18nProvider>
          <SessionProvider>
            <ToastProvider>
              <ErrorBoundary>
                <Gate />
              </ErrorBoundary>
            </ToastProvider>
          </SessionProvider>
        </I18nProvider>
      </PersistQueryClientProvider>
    </SafeAreaProvider>
  );
}

// Upar wale gear/bell ka click animation: gear halka ghoomta hai,
// bell halka hilta hai, dabne par scale .92 aur peeche halka
// light-blue wash — bilkul tab switch wala feel (web dashboard.css
// press-glow rgba(29,127,224,.14) + hover accent-soft #E0F2FE),
// taaki saaf lage button daba hai (Prakash, 27 Dec 2026).
function HeaderIconButton({
  icon,
  label,
  kind,
  badge,
  onPress,
}: {
  icon: IconName;
  label: string;
  kind: 'gear' | 'bell' | 'help';
  badge?: number;
  onPress: () => void;
}) {
  // Help entry par sada sparkles nahi — wahi AI robot logo jo
  // floating button aur chat avatar par hai, ek hi pehchan.
  const v = useRef(new Animated.Value(0)).current;
  const press = () => {
    v.setValue(0);
    Animated.sequence([
      Animated.timing(v, { toValue: 1, duration: 160, useNativeDriver: true }),
      Animated.spring(v, { toValue: 0, friction: 4, tension: 140, useNativeDriver: true }),
    ]).start();
    onPress();
  };
  const rotate = v.interpolate({
    inputRange: [0, 1],
    outputRange:
      kind === 'gear' ? ['0deg', '70deg'] : kind === 'help' ? ['0deg', '-14deg'] : ['0deg', '18deg'],
  });
  const scale = v.interpolate({ inputRange: [0, 1], outputRange: [1, 0.92] });
  return (
    <Pressable
      onPress={press}
      accessibilityRole="button"
      accessibilityLabel={label}
      hitSlop={10}
      style={({ pressed }) => [styles.iconBtn, pressed && styles.iconBtnPressed]}
    >
      {/* Press wash — tab wali halki neeli roshni, dabte hi aati hai,
          chhodte hi gayab. Gol ripple nahi, poora dabba rangta hai. */}
      <Animated.View
        pointerEvents="none"
        style={[styles.iconBtnWash, { opacity: v }]}
      />
      <Animated.View style={{ transform: [{ rotate }, { scale }] }}>
        {kind === 'help' ? (
          <HelpBotLogo size={24} variant="plain" />
        ) : (
          <Ionicons name={icon} size={20} color="#1D6FD1" />
        )}
      </Animated.View>
      {badge && badge > 0 ? (
        <View style={styles.bellBadge}>
          <Text style={styles.bellBadgeText}>{badge > 99 ? '99+' : badge}</Text>
        </View>
      ) : null}
    </Pressable>
  );
}

// Help Bot floating button (Prakash, 28 Dec 2026) — har screen
// par, Expo ke floating icon jaisa DRAGGABLE: ungli se pakadkar
// kahin bhi ghaseeto, chhodne par sabse paas wale kinare
// (left/right) par smooth snap, jagah AsyncStorage me yaad
// rehti hai. Chhota tap = chat khule, drag ke baad chat nahi
// khulta. Screen ke andar hi rehta hai (topbar ke neeche, tab
// bar ke upar). Login par Shell hai hi nahi; help bot screen
// aur keyboard khule par chhup jata hai (Shell me gate).
const HELP_FAB_SIZE = 56;
const HELP_FAB_KEY = 'help-fab-pos-v1';

function HelpFab({
  label,
  bottom,
  topLimit,
  onPress,
}: {
  label: string;
  bottom: number;
  topLimit: number;
  onPress: () => void;
}) {
  const { width, height } = useWindowDimensions();
  const scale = useRef(new Animated.Value(1)).current;
  const pos = useRef(new Animated.ValueXY({ x: 0, y: 0 })).current;
  const current = useRef({ x: 0, y: 0 });
  const start = useRef({ x: 0, y: 0 });
  const moved = useRef(false);
  const ready = useRef(false);

  const minX = 12;
  const maxX = Math.max(minX, width - HELP_FAB_SIZE - 12);
  const minY = topLimit;
  const maxY = Math.max(minY, height - bottom - HELP_FAB_SIZE);
  const clamp = (x: number, y: number) => ({
    x: Math.min(maxX, Math.max(minX, x)),
    y: Math.min(maxY, Math.max(minY, y)),
  });

  // Pehli jagah: neeche-right; yaad rakhi jagah ho to wahi.
  useEffect(() => {
    let alive = true;
    const fallback = clamp(maxX, maxY);
    current.current = fallback;
    pos.setValue(fallback);
    AsyncStorage.getItem(HELP_FAB_KEY)
      .then((raw) => {
        if (!alive || !raw) return;
        try {
          const saved = JSON.parse(raw) as {
            side?: string;
            yRatio?: number;
          };
          const y =
            typeof saved.yRatio === 'number'
              ? saved.yRatio * height
              : fallback.y;
          const next = clamp(saved.side === 'left' ? minX : maxX, y);
          current.current = next;
          pos.setValue(next);
        } catch {
          // kharab saved value — default jagah hi rahegi
        }
      })
      .catch(() => undefined)
      .finally(() => {
        ready.current = true;
      });
    return () => {
      alive = false;
    };
    // Sirf pehli baar; size badle to release par clamp ho jayega.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pan = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponder: (_e, g) =>
        Math.abs(g.dx) > 4 || Math.abs(g.dy) > 4,
      onPanResponderGrant: () => {
        moved.current = false;
        start.current = { ...current.current };
        Animated.spring(scale, {
          toValue: 0.94,
          friction: 6,
          tension: 220,
          useNativeDriver: false,
        }).start();
      },
      onPanResponderMove: (_e, g) => {
        if (Math.abs(g.dx) > 6 || Math.abs(g.dy) > 6) {
          moved.current = true;
        }
        const next = clamp(
          start.current.x + g.dx,
          start.current.y + g.dy,
        );
        current.current = next;
        pos.setValue(next);
      },
      onPanResponderRelease: () => {
        Animated.spring(scale, {
          toValue: 1,
          friction: 5,
          tension: 180,
          useNativeDriver: false,
        }).start();
        if (!moved.current) {
          onPress();
          return;
        }
        // Paas wale kinare par smooth snap + jagah yaad rakho.
        const side =
          current.current.x + HELP_FAB_SIZE / 2 < width / 2
            ? 'left'
            : 'right';
        const target = clamp(side === 'left' ? minX : maxX,
          current.current.y);
        current.current = target;
        Animated.spring(pos, {
          toValue: target,
          friction: 7,
          tension: 120,
          useNativeDriver: false,
        }).start();
        AsyncStorage.setItem(
          HELP_FAB_KEY,
          JSON.stringify({
            side,
            yRatio: height > 0 ? target.y / height : 0,
          }),
        ).catch(() => undefined);
      },
      onPanResponderTerminate: () => {
        Animated.spring(scale, {
          toValue: 1,
          friction: 5,
          tension: 180,
          useNativeDriver: false,
        }).start();
      },
    }),
  ).current;

  return (
    <Animated.View
      {...pan.panHandlers}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={[
        styles.helpFabWrap,
        {
          transform: [
            { translateX: pos.x },
            { translateY: pos.y },
            { scale },
          ],
        },
      ]}
    >
      <HelpBotLogo size={HELP_FAB_SIZE} />
    </Animated.View>
  );
}

function Gate() {
  const { state } = useSession();
  // Signed-out me login/signup switch — "Start a new setup" app ke
  // andar SignupScreen kholta hai, website redirect band (Prakash,
  // 27 Dec 2026). Phone ka back button signup se login par wapas
  // lata hai, app band nahi karta.
  const [authScreen, setAuthScreen] = useState<'login' | 'signup'>('login');
  useEffect(() => {
    if (state.status !== 'signedOut' || authScreen !== 'signup') return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      setAuthScreen('login');
      return true;
    });
    return () => sub.remove();
  }, [state.status, authScreen]);
  // Logout/session-end par hamesha login se shuru.
  useEffect(() => {
    if (state.status === 'signedIn') setAuthScreen('login');
  }, [state.status]);
  if (state.status === 'checking') {
    return (
      <View style={styles.loading}>
        <FxPop>
          <Gradient colors={GRADIENTS.mark} style={styles.splashMark}>
            <Text style={styles.splashMarkText}>AI</Text>
          </Gradient>
        </FxPop>
        <ActivityIndicator color={colors.brand} style={{ marginTop: 18 }} />
      </View>
    );
  }
  if (state.status === 'signedOut') {
    return authScreen === 'signup' ? (
      <SignupScreen onBack={() => setAuthScreen('login')} />
    ) : (
      <LoginScreen
        notice={state.notice}
        onSignup={() => setAuthScreen('signup')}
      />
    );
  }
  return <Shell />;
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return 'AI';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

function Shell() {
  const { state, signOut } = useSession();
  const { t, lang } = useI18n();
  const { showToast } = useToast();
  const business = state.status === 'signedIn' ? state.business : null;
  const businessName = business?.name ?? 'WhatsApp AI OS';
  // Bell / More item / Home shortcut se khulne wali andar ki screen —
  // tab bar ke upar, back ke saath. Bottom nav hamesha dikhta hai,
  // web dashboard ki tarah. Ek ke upar ek khule to stack banta hai,
  // back dabane par ek-ek karke band hoti hai.
  // Abhi-abhi signup karke aaye hon to pehli baar seedha Review
  // setup khula mile — naya business onboarding pending hota hai,
  // wahi se setup poora hoga. Back dabane par normal Home/tabs.
  // Login ya app-restart par ye nahi hota (justSignedUp sirf
  // signUp set karta hai).
  const justSignedUp =
    state.status === 'signedIn' &&
    state.role === 'owner' &&
    state.justSignedUp === true;
  const [detailStack, setDetailStack] = useState<Detail[]>(() =>
    justSignedUp
      ? [{ kind: 'more', titleKey: MORE_TITLE_KEYS.setup, moreKey: 'setup' }]
      : [],
  );
  const detail = detailStack[detailStack.length - 1] ?? null;
  const pushDetail = (d: Detail) =>
    setDetailStack((stack) => {
      // Wahi screen dobara stack par nahi (audit medium) — upar
      // wali hi wahi ho to kuch mat karo.
      const top = stack[stack.length - 1];
      const same =
        top &&
        top.kind === d.kind &&
        (d.kind !== 'more' || (top.kind === 'more' && top.moreKey === d.moreKey)) &&
        (d.kind !== 'booking' ||
          (top.kind === 'booking' && top.bookingId === d.bookingId));
      return same ? stack : [...stack, d];
    });
  const popDetail = () => setDetailStack((stack) => stack.slice(0, -1));
  const clearDetail = () => setDetailStack([]);

  // Phone ka back button (Prakash, 27 Dec 2026): andar wali screen
  // khuli ho to back wahi kare jo upar wala back arrow karta hai —
  // screen band, pichhli jagah par wapas, app band NA ho. Koi andar
  // wali screen na khuli ho to handler lagta hi nahi, back ka normal
  // behaviour rehta hai. Login par ye Shell hai hi nahi.
  useEffect(() => {
    if (detailStack.length === 0) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      popDetail();
      return true;
    });
    return () => sub.remove();
  }, [detailStack.length]);
  const insets = useSafeAreaInsets();
  const navRef = useRef<{ navigate: (name: string) => void } | null>(null);
  // Floating help button keyboard khulne par chhup jaye, taaki
  // typing bar / input kabhi na dhake.
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  useEffect(() => {
    const show = Keyboard.addListener('keyboardDidShow', () =>
      setKeyboardOpen(true),
    );
    const hide = Keyboard.addListener('keyboardDidHide', () =>
      setKeyboardOpen(false),
    );
    return () => {
      show.remove();
      hide.remove();
    };
  }, []);
  // Role session se pakka aata hai; role na mile to owner
  // (purana session). Team = sirf roz ka kaam.
  const isOwner = state.status === 'signedIn' && state.role === 'owner';
  const helpBotOpen = detail?.kind === 'more' && detail.moreKey === 'helpbot';

  // Bell badge — halka endpoint, 30 second me taza (web poll jaisa).
  const badgeQ = useQuery({
    queryKey: queryKeys.notificationsBadge,
    queryFn: api.notificationsBadge,
    refetchInterval: 30_000,
  });
  // Web bottom-nav: Approvals par pending badge, More par dot.
  // Badge ka asal sach wahi hai jo Today card dikhata hai —
  // home.today.pending_approvals (backend _pending_approvals_count,
  // stale pehle expire). Pehle badge approvals.total se aata tha
  // aur home query me refetchInterval nahi tha, isliye card purane
  // cache par 0 aur badge fresh 1 dikh sakta tha (Prakash ka
  // screenshot, 27 Dec 2026). Ab Shell home query ko 30 second
  // me taaza rakhta hai — wahi cache HomeScreen bhi padhta hai,
  // isliye card aur badge hamesha ek hi number dikhayenge.
  // Home data na mile tabhi approvals.total fallback hai.
  // Bell badge isse bilkul alag hai: unread notifications.
  const homeQ = useQuery({
    queryKey: queryKeys.home,
    queryFn: api.home,
    refetchInterval: 30_000,
  });
  const approvalsQ = useQuery({
    queryKey: queryKeys.approvals,
    queryFn: () => api.approvals(),
    refetchInterval: 30_000,
  });
  const pendingApprovals =
    homeQ.data?.today.pending_approvals ?? approvalsQ.data?.total ?? 0;
  // Topbar AI status asal sach se (audit Critical 3): home payload
  // pehle, phir /me business. Dono na mile to "pata nahi" — jhootha
  // AI ON kabhi nahi. WhatsApp disconnect = AI band saaf dikhega.
  const aiActive = homeQ.data?.ai_active ?? business?.ai_active;
  const waConnected =
    homeQ.data?.whatsapp_connected ?? business?.whatsapp_connected;
  const aiOn = aiActive === true && waConnected !== false;
  const aiKnown = aiActive !== undefined || waConnected !== undefined;
  const aiLabel = aiOn
    ? t('base.ai_on')
    : aiKnown
      ? t('audit.ai_off')
      : t('audit.ai_unknown');
  const bizType =
    homeQ.data?.business_type ?? business?.business_type ?? business?.type;
  const cat = categoryWords(bizType, lang);
  // Login ke baad saare tabs ka data pehle se la lo — pehla tab
  // switch bhi turant, cache se. Notifications sabse pehle.
  useEffect(() => {
    void queryClient.prefetchInfiniteQuery({
      queryKey: queryKeys.notifications,
      queryFn: ({ pageParam }: { pageParam: number }) =>
        api.notifications(30, pageParam),
      initialPageParam: 0,
      getNextPageParam: (last) =>
        last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
    });
    void queryClient.prefetchQuery({ queryKey: queryKeys.home, queryFn: api.home });
    // Bookings/Approvals/Leads screens useInfiniteQuery hain —
    // prefetch bhi infinite shape me hi hoga. Plain prefetchQuery
    // same key ke neeche non-infinite data daal deta tha, phir
    // screen khulte hi pages undefined par crash (29 Dec).
    void queryClient.prefetchInfiniteQuery({
      queryKey: queryKeys.bookings(todayInTz(business?.timezone)),
      queryFn: ({ pageParam }: { pageParam: number }) =>
        api.bookings(todayInTz(business?.timezone), undefined, 50, pageParam),
      initialPageParam: 0,
      getNextPageParam: (last) =>
        last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
    });
    void queryClient.prefetchInfiniteQuery({
      queryKey: queryKeys.approvals,
      queryFn: ({ pageParam }: { pageParam: number }) =>
        api.approvals(50, pageParam),
      initialPageParam: 0,
      getNextPageParam: (last) =>
        last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
    });
    void queryClient.prefetchInfiniteQuery({
      queryKey: queryKeys.leads,
      queryFn: ({ pageParam }: { pageParam: number }) => api.leads(50, pageParam),
      initialPageParam: 0,
      getNextPageParam: (last) =>
        last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
    });
  }, []);
  // Naya notification aaye to uske type ki awaaz — refetch par naye
  // id ka pata lagakar, purane par dobara kabhi nahi. Pehli list
  // par awaaz nahi (wo purane hain).
  const seenNotifIds = useRef<Set<number> | null>(null);
  // Asal push aur poll dono ek hi booking par awaaz na bajayein:
  // title+type ka aakhri alert yaad rakho, 15 second ke andar
  // dohra alert chup rahega.
  const lastAlertRef = useRef<Map<string, number>>(new Map());
  const alertOnce = (key: string): boolean => {
    const now = Date.now();
    const last = lastAlertRef.current.get(key) ?? 0;
    if (now - last < 15_000) return false;
    lastAlertRef.current.set(key, now);
    return true;
  };
  // Notification late ki asal wajah yahi thi: watch poll 30
  // second ka tha, booking screen focus par turant dikh jati
  // thi par banner/awaaz agle poll tak rukti thi. Ab foreground
  // me 5 second poll (sirf ek halki list query — battery/server
  // bojh kam), background me poll band (asal push Firebase
  // setup ke baad wahan kaam karega).
  const notifQ = useQuery({
    queryKey: ['notifications', 'watch'] as const,
    queryFn: () => api.notifications(30, 0),
    refetchInterval: () =>
      AppState.currentState === 'active' ? 5_000 : false,
    refetchIntervalInBackground: false,
  });
  useEffect(() => {
    const items = notifQ.data?.items;
    if (!items) return;
    if (seenNotifIds.current === null) {
      seenNotifIds.current = new Set(items.map((n) => n.id));
      return;
    }
    const fresh = items.filter((n) => !seenNotifIds.current?.has(n.id));
    fresh.forEach((n) => seenNotifIds.current?.add(n.id));
    if (!fresh.length) return;
    const soundOf = (type: string) =>
      type === 'booking'
        ? 'booking'
        : type === 'approval'
          ? 'approval'
          : type === 'handoff'
            ? 'handoff'
            : type === 'lead'
              ? 'order'
              : 'report';
    // Turant local notification (Expo Go me bhi chalega) —
    // ek saath bahut saari aayein to pehli 3 hi banner banegi,
    // baaki list/badge me dikhengi, spam nahi hoga.
    fresh.slice(0, 3).forEach((n) => {
      void showLocalNotification(n.title, n.body, {
        type: n.type,
        link: n.link,
        notifId: n.id,
      });
    });
    const first = fresh[0];
    if (alertOnce(`${first.type}:${first.title}`)) {
      showToast(first.title, soundOf(first.type));
    }
    // Badge/Home/Bookings bhi turant taza — notification ke
    // saath number bhi late na dikhe.
    void queryClient.invalidateQueries({
      queryKey: queryKeys.notificationsBadge,
    });
    void queryClient.invalidateQueries({ queryKey: queryKeys.home });
    void queryClient.invalidateQueries({ queryKey: ['bookings'] });
    void queryClient.invalidateQueries({ queryKey: ['approvals'] });
    void queryClient.invalidateQueries({
      queryKey: queryKeys.notifications,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notifQ.data]);

  // Web base.html ki fresh-chip: topbar ke neeche "Live · updated
  // <time>", time asal last successful poll ka (web dashboard.js
  // freshOk/freshFail jaisa). Yahan poll bell badge wala hai
  // (30 second). 2 baar fail ho to chip amber stale ho jati hai,
  // jhootha ticking time kabhi nahi.
  const freshTime = badgeQ.dataUpdatedAt
    ? new Date(badgeQ.dataUpdatedAt).toLocaleTimeString([], {
        hour: 'numeric',
        minute: '2-digit',
      })
    : '…';
  const freshStale = badgeQ.isError && badgeQ.failureCount >= 2;
  const freshLabel = freshStale
    ? t('js.conn_stale', { time: freshTime })
    : t('js.live_updated', { time: freshTime });

  const openTab = (tab: string) => {
    clearDetail();
    navRef.current?.navigate(tab);
  };
  // More ki 9 asal screens — key ya purana titleKey dono chalega
  // (Home shortcut / notification link titleKey bhejte hain).
  const openMore = (keyOrTitle: string) => {
    const byTitle = (Object.entries(MORE_TITLE_KEYS) as [MoreKey, string][])
      .find(([, title]) => title === keyOrTitle)?.[0];
    const moreKey = (byTitle ??
      (keyOrTitle === 'nav.settings' ? 'settings' : keyOrTitle)) as MoreKey;
    if (!(moreKey in MORE_TITLE_KEYS)) return;
    // Team par owner screen kisi raaste se na khule — More tile,
    // Home shortcut, notification link, push tap sab yahin rukte
    // hain. Team ko Handoff, Services (sirf price list) aur
    // Settings (sirf apna password) milega.
    const teamKeys: MoreKey[] = ['handoffs', 'services', 'settings'];
    if (!isOwner && !teamKeys.includes(moreKey)) return;
    pushDetail({ kind: 'more', titleKey: MORE_TITLE_KEYS[moreKey], moreKey });
  };
  const openBooking = (booking: BookingItem) =>
    pushDetail({ kind: 'booking', titleKey: 'nav.bookings', bookingId: booking.id });
  const openNotifLink = (link: string) => {
    if (link.includes('/approvals')) openTab('Approvals');
    else if (link.includes('/bookings')) openTab('Bookings');
    else if (link.includes('/leads')) openTab('Leads');
    else if (link.includes('/help-bot')) openMore('helpbot');
    else if (link.includes('/handoffs')) openMore('more.handoffs');
    else if (link.includes('/documents')) openMore('more.documents');
    else if (link.includes('/services')) openMore('nav.services');
    else if (link.includes('/report')) openMore('more.report');
    else if (link.includes('/settings')) openMore('nav.settings');
    else if (link.includes('/evals')) openMore('evals');
    else if (link.includes('/security')) openMore('security');
    else if (link.includes('/test-chat') || link.includes('/chat')) openMore('testchat');
    else if (link.includes('/setup')) openMore('setup');
    else if (link.includes('/notifications')) {
      clearDetail();
      pushDetail({ kind: 'notifications', titleKey: 'nav.notifications' });
    } else {
      // Unknown link par chup-chaap Home nahi — notifications list
      // khulegi jahan asal baat dikhegi (audit medium).
      clearDetail();
      pushDetail({ kind: 'notifications', titleKey: 'nav.notifications' });
    }
  };

  // Step 5 push: login ke baad permission + token register (Expo
  // Go me chup-chaap skip, crash nahi), tap par sambandhit
  // screen, foreground me web jaisa toast + type ki awaaz.
  useEffect(() => {
    // Team login: push token register kabhi nahi, aur is phone
    // par pehle se laga owner token bhi hata do taaki owner ki
    // notification team ko na jaye. Tap/received listener phir
    // bhi rahega (local notification ka tap kaam kare).
    setPushAllowed(isOwner);
    if (!isOwner) void unregisterPushToken();
    else void registerPushToken().then(async (status) => {
      if (status !== 'denied') return;
      // Har login par wahi toast nahi (audit low) — ek baar batao.
      try {
        const seen = await AsyncStorage.getItem('m7.push-denied-told');
        if (seen) return;
        await AsyncStorage.setItem('m7.push-denied-told', '1');
      } catch {
        // Storage fail ho to bhi toast ek baar chalega.
      }
      showToast(t('app.push_denied'), null);
    });
    const rollSub = watchPushTokenRoll();
    const openFromPush = (data: PushTapData) => {
      if (data.link) openNotifLink(data.link);
      else if (data.type === 'approval') openTab('Approvals');
      else if (data.type === 'booking') openTab('Bookings');
      else if (data.type === 'lead') openTab('Leads');
      else if (data.type === 'handoff') openMore('more.handoffs');
      else if (data.type === 'security') openMore('security');
      else if (data.type === 'evals') openMore('evals');
      else if (data.type === 'test_chat' || data.type === 'test-chat') openMore('testchat');
      else if (data.type === 'setup') openMore('setup');
      else if (data.type === 'document') openMore('more.documents');
      else if (data.type === 'report') openMore('more.report');
      else pushDetail({ kind: 'notifications', titleKey: 'nav.notifications' });
      void queryClient.invalidateQueries();
    };
    const tapSub = watchNotificationTap(openFromPush);
    const recvSub = watchNotificationReceived((title, data) => {
      const sound =
        data.type === 'booking'
          ? 'booking'
          : data.type === 'approval'
            ? 'approval'
            : data.type === 'handoff'
              ? 'handoff'
              : data.type === 'lead'
                ? 'order'
                : 'report';
      if (title && alertOnce(`${data.type ?? ''}:${title}`))
        showToast(title, sound);
      void queryClient.invalidateQueries();
    });
    void initialNotificationTap().then((data) => {
      if (data && (data.link || data.type)) openFromPush(data);
    });
    return () => {
      rollSub.remove();
      tapSub.remove();
      recvSub.remove();
    };
    // Role badle (user baad me taza ho) to push gate phir lage.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOwner]);

  // Audit3-D offline queue: net wapas aane ka koi NetInfo
  // package nahi hai — app khulne/foreground par aur har 30
  // second me ruka kaam bhejne ki koshish hogi. Server
  // idempotency se dohra kaam nahi hoga.
  useEffect(() => {
    let alive = true;
    const flush = () => {
      void flushOfflineQueue()
        .then((r) => {
          if (alive && r.sent > 0) {
            showToast(t('offline.sent'), 'success');
            void queryClient.invalidateQueries();
          }
        })
        .catch(() => undefined);
    };
    flush();
    const timer = setInterval(flush, 30000);
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') flush();
    });
    return () => {
      alive = false;
      clearInterval(timer);
      sub.remove();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Phone ke app-icon badge par unread count sahi rakho.
  useEffect(() => {
    void setAppBadge(badgeQ.data?.unread_count ?? 0);
  }, [badgeQ.data?.unread_count]);

  return (
        <NavigationContainer ref={navRef as never}>
          <StatusBar style="dark" />
          <Tab.Navigator
            tabBar={(props) => (
              <LightningTabBar
                {...props}
                onTabPress={clearDetail}
                approvalsBadge={pendingApprovals}
                bookingsLabel={cat.list}
                moreDot={
                  pendingApprovals > 0 ||
                  (badgeQ.data?.unread_count ?? 0) > 0
                }
              />
            )}
            screenOptions={{
              header: () => (
                <View style={styles.headerWrap}>
                <View style={[styles.topbar, { paddingTop: insets.top + 10 }]}>
                  <View style={styles.brandWrap}>
                    <View>
                      {business?.logo_url ? (
                        <BusinessLogo logoUrl={business.logo_url} name={businessName} size={42} />
                      ) : (
                        <Gradient colors={GRADIENTS.mark} style={styles.avatar}>
                          <Text style={styles.avatarText}>{initials(businessName)}</Text>
                        </Gradient>
                      )}
                      <View
                        style={[
                          styles.presence,
                          { backgroundColor: aiOn ? '#22C55E' : '#94A3B8' },
                        ]}
                      />
                    </View>
                    <View>
                      <Text style={styles.brandName} numberOfLines={1}>{businessName}</Text>
                      <View
                        style={[
                          styles.aiPill,
                          !aiOn && styles.aiPillOff,
                        ]}
                        accessibilityRole="text"
                        accessibilityLabel={aiLabel}
                      >
                        <AiPulseDot color={aiOn ? '#15803D' : '#64748B'} size={6} />
                        <Text
                          style={[
                            styles.aiPillText,
                            !aiOn && styles.aiPillTextOff,
                          ]}
                          numberOfLines={1}
                        >
                          {aiLabel}
                        </Text>
                      </View>
                    </View>
                  </View>
                  <View style={styles.headerActions}>
                    {isOwner ? (
                      <HeaderIconButton
                        icon="sparkles-outline"
                        kind="help"
                        label={t('help.title')}
                        onPress={() => openMore('helpbot')}
                      />
                    ) : null}
                    <HeaderIconButton
                      icon="settings-outline"
                      kind="gear"
                      label={t('nav.settings')}
                      onPress={() => openMore('nav.settings')}
                    />
                    <HeaderIconButton
                      icon="notifications-outline"
                      kind="bell"
                      label={t('nav.notifications')}
                      badge={badgeQ.data?.unread_count ?? 0}
                      onPress={() =>
                        pushDetail({ kind: 'notifications', titleKey: 'nav.notifications' })
                      }
                    />
                  </View>
                </View>
                <View style={styles.freshRow}>
                  <View
                    style={[styles.freshChip, freshStale && styles.freshChipStale]}
                    accessibilityRole="text"
                    accessibilityLabel={freshLabel}
                  >
                    <View
                      style={[styles.freshDot, freshStale && styles.freshDotStale]}
                    />
                    <Text
                      style={[styles.freshText, freshStale && styles.freshTextStale]}
                    >
                      {freshLabel}
                    </Text>
                  </View>
                </View>
                </View>
              ),
              lazy: true,
              freezeOnBlur: false,
            }}
          >
            <Tab.Screen name="Home">
              {() => (
                <HomeScreen
                  onOpenTab={openTab}
                  onOpenMore={openMore}
                  onOpenBooking={openBooking}
                />
              )}
            </Tab.Screen>
            <Tab.Screen name="Bookings">
              {() => <BookingsScreen onOpenBooking={openBooking} />}
            </Tab.Screen>
            <Tab.Screen name="Approvals">
              {() => (
                <ApprovalsScreen onOpenSettings={() => openMore('nav.settings')} />
              )}
            </Tab.Screen>
            <Tab.Screen name="Leads" component={LeadsScreen} />
            <Tab.Screen name="More">
              {() => (
                <MoreScreen
                  onOpen={(item: MoreItem) => openMore(item.key)}
                  onLogout={() => void signOut()}
                />
              )}
            </Tab.Screen>
          </Tab.Navigator>
          {detail && (
            <View
              style={[
                styles.detailRoot,
                { bottom: TAB_BAR_HEIGHT + insets.bottom },
              ]}
            >
              <View style={[styles.detailHeader, { paddingTop: insets.top + 10 }]}>
                <Pressable
                  onPress={popDetail}
                  accessibilityRole="button"
                  accessibilityLabel={t('audit.back')}
                  hitSlop={10}
                  style={styles.backBtn}
                >
                  <Ionicons name="arrow-back" size={24} color={colors.brandInk} />
                </Pressable>
                <Text style={styles.detailTitle}>
                  {detail.kind === 'booking'
                    ? cat.list
                    : detail.kind === 'more' && detail.moreKey === 'services'
                      ? cat.services
                      : t(detail.titleKey)}
                </Text>
                <View style={styles.detailSpacer} />
              </View>
              <FxScreen
                key={detail.kind === 'booking' ? `booking-${detail.bookingId}` : detail.kind === 'more' ? `more-${detail.moreKey}` : detail.titleKey}
              >
                {detail.kind === 'notifications' ? (
                  <NotificationsScreen onOpenLink={openNotifLink} />
                ) : detail.kind === 'booking' ? (
                  <BookingDetailScreen bookingId={detail.bookingId} />
                ) : detail.moreKey === 'helpbot' ? (
                  <HelpBotScreen />
                ) : detail.moreKey === 'handoffs' ? (
                  <HandoffsScreen />
                ) : detail.moreKey === 'services' ? (
                  <ServicesScreen />
                ) : detail.moreKey === 'documents' ? (
                  <DocumentsScreen onOpenTestChat={() => openMore('testchat')} />
                ) : detail.moreKey === 'report' ? (
                  <ReportScreen onOpenTab={openTab} />
                ) : detail.moreKey === 'evals' ? (
                  <EvalsScreen />
                ) : detail.moreKey === 'security' ? (
                  <SecurityScreen />
                ) : detail.moreKey === 'testchat' ? (
                  <TestChatScreen onGoHome={() => openTab('Home')} />
                ) : detail.moreKey === 'settings' ? (
                  <SettingsScreen
                    onOpenTestChat={() => openMore('testchat')}
                    onOpenSetup={() => openMore('setup')}
                    onLogout={() => void signOut()}
                  />
                ) : (
                  <SetupReviewScreen
                    onOpenDocuments={() => openMore('documents')}
                    onOpenSettings={() => openMore('settings')}
                    onFinish={() => openTab('Home')}
                  />
                )}
              </FxScreen>
            </View>
          )}
          {isOwner && !helpBotOpen && !keyboardOpen ? (
            <HelpFab
              label={t('help.title')}
              bottom={TAB_BAR_HEIGHT + insets.bottom + 16}
              topLimit={insets.top + 72}
              onPress={() => openMore('helpbot')}
            />
          ) : null}
        </NavigationContainer>
  );
}

const styles = StyleSheet.create({
  // Web topbar: avatar + business naam + AI pill, dahine gear phir bell,
  // dono 42px safed dabbe me (dashboard.css .topbar/.gear-btn/.bell).
  headerWrap: { backgroundColor: colors.bg },
  topbar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: colors.surface,
    borderBottomWidth: 1,
    borderBottomColor: colors.line,
    paddingHorizontal: 16,
    paddingBottom: 10,
  },
  // Web dashboard.css .fresh-chip hu-bahu: safed pill, halki border,
  // hara dot, 12px bold muted shabd; stale par amber.
  // Solid bg zaroori: warna scroll hoti content Live chip ke
  // peeche se dikhti thi aur strip aadhi dhaki lagti thi.
  freshRow: {
    flexDirection: 'row',
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 8,
    backgroundColor: colors.bg,
  },
  freshChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 999,
    paddingVertical: 5,
    paddingHorizontal: 11,
  },
  freshChipStale: { backgroundColor: '#FFF7E6', borderColor: '#F2D5A0' },
  freshDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: '#15803D' },
  freshDotStale: { backgroundColor: '#D97706' },
  freshText: { fontFamily: fonts.bodyBold, fontSize: 12, color: '#45698C' },
  freshTextStale: { color: '#92400E' },
  // Help Bot button judne par lamba business naam sikude, button na dabe.
  brandWrap: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 10 },
  avatar: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: { color: '#fff', fontFamily: fonts.bodyBold, fontSize: 16 },
  presence: {
    position: 'absolute',
    right: 0,
    bottom: 0,
    width: 12,
    height: 12,
    borderRadius: 6,
    backgroundColor: '#22C55E',
    borderWidth: 2.5,
    borderColor: '#fff',
  },
  brandName: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  aiPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    alignSelf: 'flex-start',
    marginTop: 3,
    backgroundColor: '#E7F6EC',
    borderRadius: 999,
    paddingVertical: 2,
    paddingHorizontal: 8,
  },
  aiDot: { width: 6, height: 6, borderRadius: 3, backgroundColor: '#15803D' },
  aiPillText: { fontFamily: fonts.bodyBold, fontSize: 11.5, color: '#15803D' },
  aiPillOff: { backgroundColor: '#F1F5F9' },
  aiPillTextOff: { color: '#475569' },
  headerActions: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 0 },
  iconBtn: {
    width: 44,
    height: 44,
    borderRadius: 13,
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: colors.line,
    alignItems: 'center',
    justifyContent: 'center',
    // overflow hidden NAHI — web Q11 wala hi bug: badge dabbe ke
    // bahar top:-6/right:-6 par hai, hidden use kaat deta tha
    // (Prakash ka screenshot, 27 Dec 2026). Press wash ka apna
    // borderRadius hai, isliye wash par koi asar nahi.
    overflow: 'visible',
    // Web .gear-btn/.bell shadow: 0 2px 8px rgba(15,45,90,.06)
    shadowColor: '#0F2D5A',
    shadowOpacity: 0.06,
    shadowRadius: 4,
    shadowOffset: { width: 0, height: 2 },
    elevation: 1,
  },
  // Web hover/press background accent-soft #E0F2FE — tab wash wala rang.
  iconBtnPressed: { backgroundColor: colors.accentSoft },
  // Web .bell-badge hu-bahu: top/right -6, min 20x20, gol,
  // 11px bold, 2px safed border, zIndex 2.
  bellBadge: {
    position: 'absolute',
    top: -6,
    right: -6,
    minWidth: 20,
    height: 20,
    borderRadius: 999,
    backgroundColor: '#DC2626',
    borderWidth: 2,
    borderColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 5,
    zIndex: 2,
    elevation: 2,
  },
  bellBadgeText: { color: '#fff', fontFamily: fonts.bodyBold, fontSize: 11 },
  iconBtnWash: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    borderRadius: 13,
    backgroundColor: 'rgba(29,127,224,0.14)',
  },
  // bottom inline aata hai (tab bar + inset) — nav kabhi nahi dabta.
  detailRoot: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    backgroundColor: colors.bg,
  },
  helpFabWrap: {
    position: 'absolute',
    left: 0,
    top: 0,
    width: 56,
    height: 56,
    borderRadius: 28,
    zIndex: 30,
    elevation: 8,
    shadowColor: '#1D7FE0',
    shadowOpacity: 0.35,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 6 },
  },
  detailHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    backgroundColor: colors.surface,
    paddingBottom: 14,
    paddingHorizontal: 16,
  },
  detailTitle: {
    flex: 1,
    fontFamily: fonts.heading,
    fontSize: 20,
    color: colors.brandInk,
  },
  detailSpacer: { width: 44 },
  backBtn: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  splashMark: {
    width: 72,
    height: 72,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
    shadowColor: colors.brand,
    shadowOpacity: 0.32,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 8 },
    elevation: 6,
  },
  splashMarkText: { color: '#fff', fontFamily: fonts.bodyBold, fontSize: 24 },
  loading: {
    flex: 1,
    backgroundColor: colors.bg,
    alignItems: 'center',
    justifyContent: 'center',
  },
  tabBar: {
    flexDirection: 'row',
    backgroundColor: colors.surface,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.line,
  },
  // Selected tab ke upar patli line — tab se chhoti, kinare gol.
  indicator: {
    position: 'absolute',
    top: -1,
    left: 0,
    width: 30,
    height: 3,
    borderRadius: 999,
    overflow: 'hidden',
    flexDirection: 'row',
    zIndex: 2,
  },
  indicatorSeg: { flex: 1 },
  tab: {
    flex: 1,
    minHeight: TAB_BAR_HEIGHT,
    alignItems: 'center',
    justifyContent: 'center',
    paddingTop: 6,
    paddingBottom: 4,
  },
  tabInner: { alignItems: 'center', gap: 2 },
  // Web bottom-nav label: Inter 13px weight 600, wahi yahan.
  tabLabel: { fontFamily: fonts.bodySemi, fontSize: 11 },
  tabBadge: {
    position: 'absolute',
    top: -6,
    right: -12,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    paddingHorizontal: 4,
    backgroundColor: '#DC2626',
    borderWidth: 2,
    borderColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 2,
  },
  tabBadgeText: { color: '#fff', fontFamily: fonts.bodyBold, fontSize: 10 },
  tabDot: {
    position: 'absolute',
    top: -3,
    right: -7,
    width: 9,
    height: 9,
    borderRadius: 5,
    backgroundColor: '#DC2626',
    borderWidth: 1.5,
    borderColor: '#fff',
    zIndex: 2,
  },
  glowTop: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    height: 10,
    backgroundColor: colors.accentSoft,
  },
  glowMid: {
    position: 'absolute',
    top: 10,
    left: 0,
    right: 0,
    height: 14,
    backgroundColor: colors.accentSoft,
  },
  glowLow: {
    position: 'absolute',
    top: 24,
    left: 0,
    right: 0,
    height: 18,
    backgroundColor: colors.accentSoft,
  },
  // Icon ke upar-dahine ek pal ke liye bijli bolt.
  flashBolt: {
    position: 'absolute',
    top: -4,
    right: -10,
  },
});
