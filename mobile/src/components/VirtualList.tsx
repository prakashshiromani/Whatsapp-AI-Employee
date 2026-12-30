// Virtualized list — Audit3 hissa D (performance).
//
// ScrollView + map poori list ek saath banata tha; 200+ row par
// screen atakti thi. FlatList sirf dikhne wali row banata hai.
// Badi list wali screen (Notifications/Approvals/Handoffs) isse
// use kare; chhoti fixed list par zaroorat nahi.
import { FlatList, type FlatListProps } from 'react-native';

export function VirtualList<T extends { id: number | string }>(
  props: Omit<FlatListProps<T>, 'keyExtractor'> & {
    keyPrefix?: string;
  },
) {
  const { keyPrefix = 'row', ...rest } = props;
  return (
    <FlatList
      initialNumToRender={12}
      maxToRenderPerBatch={12}
      windowSize={7}
      removeClippedSubviews
      keyExtractor={(item) => `${keyPrefix}-${item.id}`}
      {...rest}
    />
  );
}
