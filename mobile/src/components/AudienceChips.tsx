// Audience chips — Men only / Women only / Both / Not set yet.
// Prakash ka niyam (27 Dec): chaaro hamesha EK line me, chhoti
// screen par bhi. Isliye ek hi shared component: Settings aur
// Review setup dono yahi use karte hain, dobara bhool nahi hoga.
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { colors, fonts } from '../theme';
import { Gradient, GRADIENTS } from './Gradient';

export type AudienceValue = 'mens' | 'womens' | 'both' | '';

export function AudienceChips({
  labels,
  value,
  onPick,
  disabled = false,
}: {
  labels: { mens: string; womens: string; both: string; unset: string };
  value: string;
  onPick: (v: AudienceValue) => void;
  disabled?: boolean;
}) {
  // Lambey label ko zyada chaudaai, taaki text kate nahi.
  const options: { value: AudienceValue; label: string; flex: number }[] = [
    { value: 'mens', label: labels.mens, flex: 1.05 },
    { value: 'womens', label: labels.womens, flex: 1.3 },
    { value: 'both', label: labels.both, flex: 0.7 },
    { value: '', label: labels.unset, flex: 1.2 },
  ];
  return (
    <View style={styles.row}>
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
            hitSlop={{ top: 6, bottom: 6 }}
            style={({ pressed }) => [{ flex: o.flex }, pressed && !disabled && styles.pressed]}
          >
            {active ? (
              <Gradient colors={GRADIENTS.chip} style={styles.chipActive}>
                <Text style={styles.textActive} numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.8}>
                  {o.label}
                </Text>
              </Gradient>
            ) : (
              <View style={[styles.chip, disabled && styles.chipDisabled]}>
                <Text style={styles.text} numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.8}>
                  {o.label}
                </Text>
              </View>
            )}
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'nowrap', gap: 8 },
  pressed: { transform: [{ scale: 0.97 }] },
  chip: {
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    borderRadius: 12,
    minHeight: 42,
    justifyContent: 'center',
    alignItems: 'center',
    paddingVertical: 9,
    paddingHorizontal: 4,
  },
  chipActive: {
    borderWidth: 1,
    borderColor: 'transparent',
    borderRadius: 12,
    minHeight: 42,
    justifyContent: 'center',
    alignItems: 'center',
    paddingVertical: 9,
    paddingHorizontal: 4,
  },
  chipDisabled: { backgroundColor: '#F1F5F9' },
  text: { fontFamily: fonts.bodySemi, fontSize: 12, color: colors.ink2 },
  textActive: { fontFamily: fonts.bodyBold, fontSize: 12, color: '#fff' },
});
