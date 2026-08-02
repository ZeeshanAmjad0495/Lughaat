import { useState } from "react";
import {
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import type { Dictionary } from "../lib/api";
import {
  isDictionaryOn,
  toggleDictionary,
  type Settings,
  type Theme,
} from "../lib/settings";
import { FONTS, SPACE, type Palette } from "../lib/theme";

interface Props {
  visible: boolean;
  settings: Settings;
  dictionaries: Dictionary[];
  onChange: <K extends keyof Settings>(
    key: K,
    value: Settings[K] | ((prev: Settings) => Settings[K]),
  ) => void;
  onClose: () => void;
  c: Palette;
}

export function SettingsSheet({
  visible,
  settings,
  dictionaries,
  onChange,
  onClose,
  c,
}: Props) {
  const [apiDraft, setApiDraft] = useState(settings.apiBase);
  const insets = useSafeAreaInsets();
  const s = styles(c);
  const slugs = dictionaries.map((d) => d.slug);

  const commitApi = () => {
    const url = apiDraft.trim().replace(/\/+$/, "");
    // Reject silently-broken input rather than storing it: a bad base URL makes every
    // request fail with no clue why.
    if (/^https?:\/\/.+/.test(url)) onChange("apiBase", url);
    else setApiDraft(settings.apiBase);
  };

  return (
    <Modal
      visible={visible}
      animationType="slide"
      transparent
      onRequestClose={onClose}     // Android hardware back
    >
      {/* The panel is bottom-anchored and the API address is its last field, so on a
          phone the keyboard covers both it and Done — the one control that fixes a
          broken connection, unreachable exactly when the connection is broken. */}
      <KeyboardAvoidingView
        style={s.fill}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <Pressable style={s.scrim} onPress={onClose} accessibilityRole="button">
          {/* A responder claim rather than a nested Pressable: react-native-web renders
              Pressable as <button>, and a button inside a button is invalid HTML that
              React logs on every open. Blocking the responder has the same effect. */}
          <View
            style={[s.panel, { paddingBottom: SPACE.xl + insets.bottom }]}
            onStartShouldSetResponder={() => true}
          >
            <ScrollView keyboardShouldPersistTaps="handled">
            <Text style={s.title}>الإعدادات</Text>

            <Text style={s.label}>لغة الترجمة · Translation language</Text>
            <View style={s.segmented}>
              {(["en", "ur"] as const).map((l) => (
                <Pressable
                  key={l}
                  style={[s.segment, settings.lang === l && s.segmentOn]}
                  onPress={() => onChange("lang", l)}
                  accessibilityRole="button"
                  accessibilityState={{ selected: settings.lang === l }}
                >
                  <Text style={[s.segmentText, settings.lang === l && s.segmentTextOn]}>
                    {l === "en" ? "English" : "اردو"}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={s.label}>المعاجم الافتراضية · Default dictionaries</Text>
            <View style={s.chips}>
              {dictionaries.map((d) => {
                const on = isDictionaryOn(settings.dicts, d.slug);
                return (
                  <Pressable
                    key={d.slug}
                    style={[s.chip, on && s.chipOn]}
                    onPress={() =>
                      onChange("dicts", (prev) =>
                        toggleDictionary(prev.dicts, slugs, d.slug),
                      )
                    }
                    accessibilityRole="button"
                    accessibilityState={{ selected: on }}
                  >
                    <Text style={[s.chipText, on && s.chipTextOn]}>{d.title_ar}</Text>
                  </Pressable>
                );
              })}
            </View>
            <Text style={s.hint}>At least one dictionary stays selected.</Text>

            <Text style={s.label}>المظهر · Appearance</Text>
            <View style={s.segmented}>
              {(["system", "light", "dark"] as Theme[]).map((t) => (
                <Pressable
                  key={t}
                  style={[s.segment, settings.theme === t && s.segmentOn]}
                  onPress={() => onChange("theme", t)}
                  accessibilityRole="button"
                  accessibilityState={{ selected: settings.theme === t }}
                >
                  <Text style={[s.segmentText, settings.theme === t && s.segmentTextOn]}>
                    {t === "system" ? "تلقائي" : t === "light" ? "فاتح" : "داكن"}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={s.label}>عنوان الخادم · API address</Text>
            <TextInput
              style={s.input}
              value={apiDraft}
              onChangeText={setApiDraft}
              onBlur={commitApi}
              onSubmitEditing={commitApi}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              placeholder="http://192.168.1.10:8000"
              placeholderTextColor={c.inkFaint}
              accessibilityLabel="API address"
            />
            <Text style={s.hint}>
              A phone cannot reach the laptop on localhost — use its address on your
              network.
            </Text>

            <Pressable style={s.done} onPress={onClose} accessibilityRole="button">
              <Text style={s.doneText}>تم · Done</Text>
            </Pressable>
            </ScrollView>
          </View>
        </Pressable>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = (c: Palette) =>
  StyleSheet.create({
    fill: { flex: 1 },
    scrim: { flex: 1, backgroundColor: c.scrim, justifyContent: "flex-end" },
    panel: {
      backgroundColor: c.paperRaised,
      borderTopLeftRadius: 10,
      borderTopRightRadius: 10,
      paddingHorizontal: SPACE.xl,
      paddingTop: SPACE.xl,
      // paddingBottom is applied inline from the safe-area inset: the modal renders
      // outside the app's SafeAreaView, so Done sat flush against the home indicator.
      maxHeight: "88%",
    },
    title: {
      fontFamily: FONTS.arabicBold,
      fontSize: 22,
      color: c.madder,
      textAlign: "right",
      marginBottom: SPACE.lg,
    },
    label: {
      fontSize: 11,
      letterSpacing: 1.2,
      color: c.inkFaint,
      textAlign: "right",
      marginTop: SPACE.lg,
      marginBottom: SPACE.sm,
    },
    segmented: {
      flexDirection: "row-reverse",
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
      overflow: "hidden",
    },
    segment: { flex: 1, minHeight: 44, justifyContent: "center", alignItems: "center" },
    segmentOn: { backgroundColor: c.madder },
    segmentText: { fontSize: 14, color: c.inkSoft },
    segmentTextOn: { color: c.paperRaised },

    chips: { flexDirection: "row-reverse", flexWrap: "wrap", gap: SPACE.sm },
    chip: {
      minHeight: 44,
      justifyContent: "center",
      paddingHorizontal: SPACE.md,
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 999,
    },
    chipOn: { borderColor: c.madder, backgroundColor: c.paperSunk },
    chipText: { fontFamily: FONTS.arabic, fontSize: 15, color: c.inkSoft },
    chipTextOn: { color: c.madder },

    input: {
      minHeight: 44,
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
      paddingHorizontal: SPACE.md,
      color: c.ink,
      fontSize: 15,
      writingDirection: "ltr",
      textAlign: "left",
    },
    hint: { fontSize: 12, color: c.inkFaint, marginTop: SPACE.sm, textAlign: "right" },

    done: {
      marginTop: SPACE.xl,
      minHeight: 44,
      justifyContent: "center",
      alignItems: "center",
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
    },
    doneText: { fontSize: 15, color: c.inkSoft },
  });
