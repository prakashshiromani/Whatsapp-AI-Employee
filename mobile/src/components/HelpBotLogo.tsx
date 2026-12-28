// Help Bot ka AI logo — ek hi pehchan har jagah (floating button,
// topbar, More row, chat avatar; web par wahi robot SVG mark).
// Sada sparkles/chat bubble nahi: gradient orb ke andar safed
// AI robot chehra — antenna spark-dot, gol sir, do aankhein,
// chhoti smile. Chhote size (24px) par bhi saaf padhta hai.
// Koi image file nahi, sirf View geometry — har size par crisp.
import { StyleSheet, View } from 'react-native';

import { Gradient, GRADIENTS } from './Gradient';

type Variant = 'orb' | 'plain' | 'white';

function RobotMark({ size, color }: { size: number; color: string }) {
  const s = size;
  const stroke = Math.max(1.8, s * 0.075);
  return (
    <View
      style={{ width: s, height: s, alignItems: 'center', justifyContent: 'flex-end' }}
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
    >
      {/* Antenna + spark dot */}
      <View
        style={{
          position: 'absolute',
          top: s * 0.02,
          width: s * 0.16,
          height: s * 0.16,
          borderRadius: s * 0.08,
          backgroundColor: color,
        }}
      />
      <View
        style={{
          position: 'absolute',
          top: s * 0.16,
          width: stroke,
          height: s * 0.14,
          borderRadius: stroke / 2,
          backgroundColor: color,
        }}
      />
      {/* Sir */}
      <View
        style={{
          width: s * 0.78,
          height: s * 0.62,
          marginBottom: s * 0.04,
          borderWidth: stroke,
          borderColor: color,
          borderRadius: s * 0.2,
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        <View style={{ flexDirection: 'row', gap: s * 0.2 }}>
          <View
            style={{
              width: s * 0.11,
              height: s * 0.11,
              borderRadius: s * 0.055,
              backgroundColor: color,
            }}
          />
          <View
            style={{
              width: s * 0.11,
              height: s * 0.11,
              borderRadius: s * 0.055,
              backgroundColor: color,
            }}
          />
        </View>
        {/* Smile */}
        <View
          style={{
            marginTop: s * 0.09,
            width: s * 0.26,
            height: s * 0.13,
            borderBottomWidth: stroke,
            borderBottomColor: color,
            borderBottomLeftRadius: s * 0.13,
            borderBottomRightRadius: s * 0.13,
          }}
        />
      </View>
    </View>
  );
}

export function HelpBotLogo({
  size = 24,
  variant = 'orb',
}: {
  size?: number;
  variant?: Variant;
}) {
  if (variant === 'orb') {
    return (
      <Gradient
        colors={GRADIENTS.primary}
        style={[
          styles.orb,
          { width: size, height: size, borderRadius: size / 2 },
        ]}
      >
        <RobotMark size={size * 0.72} color="#fff" />
      </Gradient>
    );
  }
  return (
    <RobotMark size={size} color={variant === 'white' ? '#fff' : '#1D6FD1'} />
  );
}

const styles = StyleSheet.create({
  orb: { alignItems: 'center', justifyContent: 'center' },
});
