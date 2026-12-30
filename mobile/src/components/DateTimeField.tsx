// DateTimeField — web dashboard jaisa calendar + clock picker
// (Prakash 27 Dec 2026, point 8 + 18). Manual typing kahin nahi:
//   mode="date" -> apna custom calendar modal (web jaisa):
//                  Sunday ki dates RED, selected blue gradient,
//                  aaj ke din par chhota dot. Native Android picker
//                  me Sunday ka rang control nahi hota, isliye
//                  calendar apna banaya hai.
//   mode="time" -> native clock picker
//                  (@react-native-community/datetimepicker,
//                  Expo SDK 58 bundled 9.2.1, Expo Go me chalta hai).
//
// API (doosri screens bhi yahi use karengi):
//   <DateTimeField
//     mode="date" | "time"
//     value={Date | null}
//     onChange={(d: Date) => void}
//     label="Choose a date"      // optional, field ke upar chhota label
//     placeholder="Choose a date" // optional, value null ho to dikhega
//     disabled={false}            // optional
//     minimumDate={Date}          // optional, sirf date mode
//     maximumDate={Date}          // optional, sirf date mode
//   />
// Date mode me onChange wali Date local midnight par hoti hai.
// Time mode me onChange wali Date me sirf ghanta/minute ka matlab
// hai (date hissa aaj ka rehta hai) — "HH:MM" chahiye to
// formatTimeHHMM(d) helper use karo, date ke liye toISODate(d).
import { Ionicons } from '@expo/vector-icons';
import DateTimePicker, { type DateTimePickerEvent } from '@react-native-community/datetimepicker';
import { useMemo, useState } from 'react';
import { Modal, Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { colors, fonts } from '../theme';
import { useI18n } from '../i18n';
import { Gradient, GRADIENTS } from './Gradient';

export interface DateTimeFieldProps {
  mode: 'date' | 'time';
  value: Date | null;
  onChange: (d: Date) => void;
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  minimumDate?: Date;
  maximumDate?: Date;
}

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];
const MONTHS_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** Date -> "YYYY-MM-DD" (local din, UTC shift nahi). */
export function toISODate(d: Date): string {
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${mm}-${dd}`;
}

/** "YYYY-MM-DD" -> local Date (midnight), galat ho to null. */
export function parseISODate(iso: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((iso || '').trim());
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Date -> "HH:MM" (24h, backend wala format). */
export function formatTimeHHMM(d: Date): string {
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** "HH:MM" -> aaj ki Date us time par, galat ho to null. */
export function parseTimeHHMM(hhmm: string): Date | null {
  const m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec((hhmm || '').trim());
  if (!m) return null;
  const d = new Date();
  d.setHours(Number(m[1]), Number(m[2]), 0, 0);
  return d;
}

/** Field par dikhne wala date label, jaise "25 Dec 2026, Friday". */
export function formatDateLabel(d: Date): string {
  const days = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  return `${d.getDate()} ${MONTHS_SHORT[d.getMonth()]} ${d.getFullYear()}, ${days[d.getDay()]}`;
}

/** Field par dikhne wala time label, jaise "10:00 AM". */
export function formatTimeLabel(d: Date): string {
  const h24 = d.getHours();
  const ampm = h24 >= 12 ? 'PM' : 'AM';
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return `${h12}:${String(d.getMinutes()).padStart(2, '0')} ${ampm}`;
}

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

export function DateTimeField({
  mode,
  value,
  onChange,
  label,
  placeholder,
  disabled = false,
  minimumDate,
  maximumDate,
}: DateTimeFieldProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const today = useMemo(() => {
    const t = new Date();
    t.setHours(0, 0, 0, 0);
    return t;
  }, []);
  // Calendar jis mahine par khula hai (value wala mahina, warna aaj).
  const [viewYear, setViewYear] = useState(() => (value ?? today).getFullYear());
  const [viewMonth, setViewMonth] = useState(() => (value ?? today).getMonth());

  const display = value
    ? mode === 'date'
      ? formatDateLabel(value)
      : formatTimeLabel(value)
    : placeholder ?? t(mode === 'date' ? 'audit.choose_date' : 'audit.choose_time');

  const openPicker = () => {
    if (disabled) return;
    if (mode === 'date') {
      const base = value ?? today;
      setViewYear(base.getFullYear());
      setViewMonth(base.getMonth());
    }
    setOpen(true);
  };

  const shiftMonth = (delta: number) => {
    const next = new Date(viewYear, viewMonth + delta, 1);
    setViewYear(next.getFullYear());
    setViewMonth(next.getMonth());
  };

  const pickDay = (day: number) => {
    const d = new Date(viewYear, viewMonth, day);
    setOpen(false);
    onChange(d);
  };

  const onNativeTime = (event: DateTimePickerEvent, picked?: Date) => {
    if (Platform.OS === 'android') setOpen(false);
    if (event.type === 'set' && picked) onChange(picked);
  };

  // Calendar grid: pehle din se pehle khaali jagah, phir saari dates.
  const firstWeekday = new Date(viewYear, viewMonth, 1).getDay();
  const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
  const cells: (number | null)[] = [
    ...Array.from({ length: firstWeekday }, () => null),
    ...Array.from({ length: daysInMonth }, (_, i) => i + 1),
  ];
  while (cells.length % 7 !== 0) cells.push(null);

  const dayDisabled = (day: number): boolean => {
    const d = new Date(viewYear, viewMonth, day);
    if (minimumDate) {
      const min = new Date(minimumDate);
      min.setHours(0, 0, 0, 0);
      if (d < min) return true;
    }
    if (maximumDate) {
      const max = new Date(maximumDate);
      max.setHours(0, 0, 0, 0);
      if (d > max) return true;
    }
    return false;
  };

  return (
    <View style={styles.wrap}>
      {label ? <Text style={styles.label}>{label}</Text> : null}
      <Pressable
        onPress={openPicker}
        disabled={disabled}
        accessibilityRole="button"
        accessibilityLabel={label ?? display}
        accessibilityState={{ disabled }}
        hitSlop={6}
        style={({ pressed }) => [
          styles.field,
          disabled && styles.fieldDisabled,
          pressed && !disabled && styles.fieldPressed,
        ]}
      >
        <Text
          style={[styles.fieldText, !value && styles.fieldPlaceholder]}
          numberOfLines={1}
          adjustsFontSizeToFit
          minimumFontScale={0.78}
        >
          {display}
        </Text>
        <Ionicons
          name={mode === 'date' ? 'calendar-outline' : 'time-outline'}
          size={19}
          color={colors.brandDeep}
        />
      </Pressable>

      {mode === 'time' && open ? (
        <DateTimePicker
          value={value ?? new Date()}
          mode="time"
          display={Platform.OS === 'ios' ? 'spinner' : 'clock'}
          onChange={onNativeTime}
        />
      ) : null}
      {mode === 'time' && open && Platform.OS === 'ios' ? (
        <Pressable
          onPress={() => setOpen(false)}
          accessibilityRole="button"
          accessibilityLabel={t('audit.done')}
          hitSlop={6}
          style={styles.iosDone}
        >
          <Text style={styles.iosDoneText}>{t('audit.done')}</Text>
        </Pressable>
      ) : null}

      {mode === 'date' ? (
        <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
          <Pressable
            style={styles.backdrop}
            accessibilityRole="button"
            accessibilityLabel={t('common.close')}
            onPress={() => setOpen(false)}
          >
            <Pressable style={styles.card} onPress={() => undefined} accessibilityViewIsModal>
              <View style={styles.calHead}>
                <Pressable
                  onPress={() => shiftMonth(-1)}
                  accessibilityRole="button"
                  accessibilityLabel={t('audit.prev_month')}
                  hitSlop={6}
                  style={styles.navBtn}
                >
                  <Ionicons name="chevron-back" size={20} color={colors.brandDeep} />
                </Pressable>
                <Text style={styles.calTitle}>
                  {MONTHS[viewMonth]} {viewYear}
                </Text>
                <Pressable
                  onPress={() => shiftMonth(1)}
                  accessibilityRole="button"
                  accessibilityLabel={t('audit.next_month')}
                  hitSlop={6}
                  style={styles.navBtn}
                >
                  <Ionicons name="chevron-forward" size={20} color={colors.brandDeep} />
                </Pressable>
              </View>
              <View style={styles.weekRow}>
                {WEEKDAYS.map((w, i) => (
                  <Text key={w} style={[styles.weekday, i === 0 && styles.sundayText]}>
                    {w}
                  </Text>
                ))}
              </View>
              <View style={styles.grid}>
                {cells.map((day, i) => {
                  if (day === null) return <View key={`empty-${i}`} style={styles.cell} />;
                  const d = new Date(viewYear, viewMonth, day);
                  const isSunday = d.getDay() === 0;
                  const isSelected = !!value && sameDay(d, value);
                  const isToday = sameDay(d, today);
                  const off = dayDisabled(day);
                  return (
                    <Pressable
                      key={day}
                      onPress={() => pickDay(day)}
                      disabled={off}
                      accessibilityRole="button"
                      accessibilityLabel={formatDateLabel(d)}
                      accessibilityState={{ selected: isSelected, disabled: off }}
                      style={({ pressed }) => [styles.cell, pressed && !off && styles.cellPressed]}
                    >
                      {isSelected ? (
                        <Gradient colors={GRADIENTS.primary} style={styles.dayCircle}>
                          <Text style={styles.dayTextSelected}>{day}</Text>
                        </Gradient>
                      ) : (
                        <View style={styles.dayCircle}>
                          <Text
                            style={[
                              styles.dayText,
                              isSunday && styles.sundayText,
                              off && styles.dayTextOff,
                            ]}
                          >
                            {day}
                          </Text>
                        </View>
                      )}
                      {isToday ? (
                        <View style={[styles.todayDot, isSelected && styles.todayDotSelected]} />
                      ) : (
                        <View style={styles.todayDotSpacer} />
                      )}
                    </Pressable>
                  );
                })}
              </View>
              <Pressable
                onPress={() => setOpen(false)}
                accessibilityRole="button"
                accessibilityLabel={t('audit.cancel')}
                hitSlop={6}
                style={styles.cancelBtn}
              >
                <Text style={styles.cancelText}>{t('audit.cancel')}</Text>
              </Pressable>
            </Pressable>
          </Pressable>
        </Modal>
      ) : null}
    </View>
  );
}

export default DateTimeField;

const styles = StyleSheet.create({
  wrap: { gap: 4 },
  label: { fontFamily: fonts.bodySemi, fontSize: 13, color: colors.ink2 },
  field: {
    minHeight: 44,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    paddingVertical: 9,
    paddingHorizontal: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 6,
    backgroundColor: '#fff',
  },
  fieldDisabled: { backgroundColor: colors.surface2, opacity: 0.6 },
  fieldPressed: { transform: [{ scale: 0.98 }] },
  fieldText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: 15, color: colors.ink2 },
  fieldPlaceholder: { fontFamily: fonts.body, color: colors.faint },
  iosDone: { alignSelf: 'flex-end', minHeight: 42, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 12 },
  iosDoneText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(20, 48, 84, 0.45)',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 18,
  },
  card: {
    width: '100%',
    maxWidth: 400,
    backgroundColor: colors.surface,
    borderRadius: 20,
    paddingHorizontal: 16,
    paddingTop: 14,
    paddingBottom: 10,
    shadowColor: '#14509E',
    shadowOpacity: 0.25,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 8 },
    elevation: 8,
  },
  calHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  calTitle: { fontFamily: fonts.bodyBold, fontSize: 16.5, color: colors.brandInk },
  navBtn: {
    width: 42,
    height: 42,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  weekRow: { flexDirection: 'row', marginTop: 8, marginBottom: 2 },
  weekday: {
    flex: 1,
    textAlign: 'center',
    fontFamily: fonts.bodyBold,
    fontSize: 12,
    color: colors.muted,
  },
  sundayText: { color: '#DC2626' },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  cell: { width: `${100 / 7}%`, alignItems: 'center', paddingVertical: 2 },
  cellPressed: { transform: [{ scale: 0.92 }] },
  dayCircle: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dayText: { fontFamily: fonts.bodySemi, fontSize: 15, color: colors.ink2 },
  dayTextSelected: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  dayTextOff: { color: colors.faint, opacity: 0.45 },
  todayDot: { width: 5, height: 5, borderRadius: 3, backgroundColor: colors.brand, marginTop: 1 },
  todayDotSelected: { backgroundColor: colors.brandInk },
  todayDotSpacer: { width: 5, height: 5, marginTop: 1 },
  cancelBtn: { minHeight: 42, alignItems: 'center', justifyContent: 'center', marginTop: 2, paddingVertical: 9, paddingHorizontal: 12 },
  cancelText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
});
