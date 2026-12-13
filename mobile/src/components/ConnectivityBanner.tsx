import React from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { useMobileStore } from "../store/useMobileStore";

interface Props {
  onCheckNow?: () => void;
}

export function ConnectivityBanner({ onCheckNow }: Props) {
  const connectivityMode = useMobileStore((s) => s.connectivityMode);
  const pendingCount = useMobileStore(
    (s) => s.pendingOrderIntents.filter((i) => i.status === "pending" || i.status === "syncing").length
  );

  if (connectivityMode === "ONLINE" && pendingCount === 0) {
    return null;
  }

  const isLocalOnly = connectivityMode === "LOCAL_NETWORK_ONLY";
  const isOffline = connectivityMode === "COMPLETELY_OFFLINE";

  return (
    <View
      style={[
        styles.bar,
        isOffline ? styles.barOffline : isLocalOnly ? styles.barLocal : styles.barSync,
      ]}
    >
      <View style={{ flex: 1 }}>
        <Text style={styles.title}>
          {isOffline
            ? "COMPLETELY OFFLINE"
            : isLocalOnly
            ? "LOCAL NETWORK ONLY (CAMPUS LAN)"
            : `ONLINE • ${pendingCount} PENDING SYNC`}
        </Text>
        <Text style={styles.sub}>
          {isOffline
            ? `Viewing cached menu, tokens & receipts.${pendingCount > 0 ? ` ${pendingCount} order intent(s) queued.` : ""}`
            : isLocalOnly
            ? "Campus network active. External online payments require internet."
            : "Synchronizing queued order intents automatically..."}
        </Text>
      </View>
      {onCheckNow && (
        <Pressable onPress={onCheckNow} style={styles.btn}>
          <Text style={styles.btnTxt}>{isOffline ? "Retry" : "Sync"}</Text>
        </Pressable>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 14,
    paddingVertical: 8,
    gap: 10,
  },
  barOffline: { backgroundColor: "#dc2626" },
  barLocal: { backgroundColor: "#d97706" },
  barSync: { backgroundColor: "#3730a3" },
  title: { color: "#ffffff", fontSize: 11, fontWeight: "900", letterSpacing: 0.4 },
  sub: { color: "#f8fafc", fontSize: 11, marginTop: 1 },
  btn: {
    backgroundColor: "rgba(255,255,255,0.22)",
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 8,
  },
  btnTxt: { color: "#ffffff", fontSize: 11, fontWeight: "800" },
});
