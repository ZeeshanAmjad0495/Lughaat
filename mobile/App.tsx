import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  SafeAreaView,
  ScrollView,
  StatusBar,
  StyleSheet,
  Text,
  TextInput,
  useColorScheme,
  View,
} from "react-native";
import { useFonts } from "expo-font";
import {
  ApiError,
  defaultApiBase,
  getDictionaries,
  search,
  type Dictionary,
  type Mode,
  type SearchResponse,
} from "./src/lib/api";
import {
  isDictionaryOn,
  reconcileDictionaries,
  toggleDictionary,
  useSettings,
} from "./src/lib/settings";
import { DictionaryCard } from "./src/components/DictionaryCard";
import { SettingsSheet } from "./src/components/SettingsSheet";
import { DARK, FONTS, LIGHT, SPACE, type Palette } from "./src/lib/theme";

const MODES: { id: Mode; ar: string }[] = [
  { id: "root", ar: "جذر" },
  { id: "headword", ar: "مدخل" },
  { id: "fulltext", ar: "نص" },
];

/** Must match `ROOT_PREFIX` in lughat/search.py. */
const ROOT_PREFIX = "جذر:";

const ar = (n: number) => n.toLocaleString("ar-EG");

export default function App() {
  const fallbackApi = useMemo(defaultApiBase, []);
  const { settings, update, setSettings, loaded } = useSettings(fallbackApi);
  const scheme = useColorScheme();

  const [fontsLoaded] = useFonts({
    [FONTS.arabic]: require("./assets/fonts/Amiri-Regular.ttf"),
    [FONTS.arabicBold]: require("./assets/fonts/Amiri-Bold.ttf"),
    [FONTS.urdu]: require("./assets/fonts/NotoNastaliqUrdu-Regular.ttf"),
  });

  const [query, setQuery] = useState("");
  const [pinnedRoot, setPinnedRoot] = useState<string | null>(null);
  const [result, setResult] = useState<SearchResponse | null>(null);
  const [dictionaries, setDictionaries] = useState<Dictionary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const inFlight = useRef<AbortController | null>(null);

  const theme: Palette =
    settings.theme === "system"
      ? scheme === "dark"
        ? DARK
        : LIGHT
      : settings.theme === "dark"
        ? DARK
        : LIGHT;
  const s = styles(theme);

  useEffect(() => {
    if (!loaded) return;
    const ac = new AbortController();
    getDictionaries(ac.signal)
      .then((ds) => {
        setDictionaries(ds);
        // Drop slugs for dictionaries that no longer exist — otherwise every search
        // returns 400 forever with no way to recover from the UI.
        setSettings((prev) => {
          const next = reconcileDictionaries(
            prev.dicts,
            ds.map((d) => d.slug),
          );
          return next === prev.dicts ? prev : { ...prev, dicts: next };
        });
      })
      .catch(() => {
        /* the search error surfaces the real problem */
      });
    return () => ac.abort();
  }, [loaded, settings.apiBase, setSettings]);

  const active = useMemo(
    () => (settings.dicts.length ? settings.dicts : undefined),
    [settings.dicts],
  );

  const run = useCallback(async (q: string, mode: Mode, dicts?: string[]) => {
    inFlight.current?.abort();
    const ac = new AbortController();
    inFlight.current = ac;
    setLoading(true);
    setError(null);
    try {
      const data = await search({ q, mode, dicts, limit: 50 }, ac.signal);
      if (ac.signal.aborted) return;
      setResult(data);
    } catch (e) {
      if (ac.signal.aborted) return;
      if (e instanceof ApiError) {
        // A reachable server that refused: the old results answer nothing now.
        setResult(null);
        setError(e.message);
      } else {
        // Transport failure: keep whatever is on screen rather than blanking it.
        setError("TRANSPORT");
      }
    } finally {
      if (!ac.signal.aborted) setLoading(false);
    }
  }, []);

  // Debounced: Arabic keyboards emit many intermediate states.
  useEffect(() => {
    if (!loaded) return;
    const q = pinnedRoot ? `${ROOT_PREFIX}${pinnedRoot}` : query.trim();
    if (!q) {
      inFlight.current?.abort();
      inFlight.current = null;
      setLoading(false);
      setError(null);
      return;
    }
    const t = setTimeout(() => run(q, settings.mode, active), 250);
    return () => clearTimeout(t);
  }, [query, pinnedRoot, settings.mode, active, run, loaded]);

  if (!fontsLoaded) {
    return (
      <SafeAreaView style={s.screen}>
        <ActivityIndicator style={{ marginTop: 80 }} color={theme.madder} />
      </SafeAreaView>
    );
  }

  const showRootChips =
    result && result.mode === "root" && result.roots.length > 1 && !result.explicit_root;

  return (
    <SafeAreaView style={s.screen}>
      <StatusBar barStyle={theme === DARK ? "light-content" : "dark-content"} />

      <View style={s.masthead}>
        <View style={s.mastheadTop}>
          <Text style={s.wordmark}>لغات</Text>
          <Text style={s.wordmarkLatin}>LUGHAT</Text>
          <View style={{ flex: 1 }} />
          <Pressable
            onPress={() => setShowSettings(true)}
            style={s.iconBtn}
            accessibilityRole="button"
            accessibilityLabel="الإعدادات"
          >
            <Text style={s.iconGlyph}>⚙</Text>
          </Pressable>
        </View>

        <View style={s.searchRow}>
          <TextInput
            style={s.input}
            value={pinnedRoot ? `${ROOT_PREFIX}${pinnedRoot}` : query}
            onChangeText={(v) => {
              setPinnedRoot(null);
              setQuery(v);
            }}
            placeholder="اكتب كلمة عربية…"
            placeholderTextColor={theme.inkFaint}
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="search"
            accessibilityLabel="بحث"
          />
          {query || pinnedRoot ? (
            <Pressable
              onPress={() => {
                setQuery("");
                setPinnedRoot(null);
                setResult(null);
                setError(null);
              }}
              style={s.clear}
              accessibilityRole="button"
              accessibilityLabel="مسح"
            >
              <Text style={s.clearGlyph}>✕</Text>
            </Pressable>
          ) : null}
        </View>

        <View style={s.modes}>
          {MODES.map((m) => (
            <Pressable
              key={m.id}
              style={[s.mode, settings.mode === m.id && s.modeOn]}
              onPress={() => update("mode", m.id)}
              accessibilityRole="button"
              accessibilityState={{ selected: settings.mode === m.id }}
            >
              <Text style={[s.modeText, settings.mode === m.id && s.modeTextOn]}>
                {m.ar}
              </Text>
            </Pressable>
          ))}
        </View>

        {dictionaries.length > 1 ? (
          <ScrollView horizontal showsHorizontalScrollIndicator={false} style={s.chipRow}>
            <View style={s.chipRowInner}>
              {dictionaries.map((d) => {
                const on = isDictionaryOn(settings.dicts, d.slug);
                return (
                  <Pressable
                    key={d.slug}
                    style={[s.chip, on && s.chipOn]}
                    onPress={() =>
                      update(
                        "dicts",
                        toggleDictionary(
                          settings.dicts,
                          dictionaries.map((x) => x.slug),
                          d.slug,
                        ),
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
          </ScrollView>
        ) : null}

        {showRootChips ? (
          <ScrollView horizontal showsHorizontalScrollIndicator={false} style={s.chipRow}>
            <View style={s.chipRowInner}>
              {result!.roots.map((r) => {
                const on = pinnedRoot === r.root;
                return (
                  <Pressable
                    key={r.root}
                    style={[s.chip, on && s.chipOn, !r.attested && s.chipUnattested]}
                    onPress={() => setPinnedRoot(on ? null : r.root)}
                    accessibilityRole="button"
                    accessibilityState={{ selected: on }}
                  >
                    <Text style={[s.chipText, on && s.chipTextOn]}>{r.root}</Text>
                    <Text style={s.chipMeta}>{r.score.toFixed(2)}</Text>
                  </Pressable>
                );
              })}
            </View>
          </ScrollView>
        ) : null}
      </View>

      <ScrollView contentContainerStyle={s.results} keyboardDismissMode="on-drag">
        {loading ? (
          <ActivityIndicator color={theme.madder} style={{ marginTop: SPACE.xl }} />
        ) : null}

        {!loading && error ? (
          <View style={s.note}>
            <Text style={s.noteText}>
              {error === "TRANSPORT" ? "تعذر الوصول إلى الخادم." : error}
            </Text>
            <Text style={s.noteHint}>
              Set the API address in Settings. Currently {settings.apiBase}.
            </Text>
          </View>
        ) : null}

        {!loading && !error && result && result.matched === 0 ? (
          <View style={s.note}>
            <Text style={s.glyph}>؟</Text>
            <Text style={s.noteText}>لا نتائج لـ {result.query}</Text>
          </View>
        ) : null}

        {!loading && !error && result && result.matched > 0 ? (
          <>
            <View style={s.resultBar}>
              <Text style={s.resultCount}>
                {ar(result.returned)}
                {result.truncated ? ` من ${ar(result.matched)}` : ""} نتيجة
              </Text>
              <View style={{ flex: 1 }} />
              <Text style={s.resultMeta}>{result.normalized}</Text>
            </View>
            {result.groups.map((g) => (
              <DictionaryCard key={g.slug} group={g} lang={settings.lang} c={theme} />
            ))}
          </>
        ) : null}

        {!result && !loading && !error ? (
          <View style={s.note}>
            <Text style={s.glyph}>ﻻ</Text>
            <Text style={s.noteText}>اكتب كلمة عربية بأي صيغة — بحركات أو بدونها.</Text>
          </View>
        ) : null}
      </ScrollView>

      <SettingsSheet
        visible={showSettings}
        settings={settings}
        dictionaries={dictionaries}
        onChange={update}
        onClose={() => setShowSettings(false)}
        c={theme}
      />
    </SafeAreaView>
  );
}

const styles = (c: Palette) =>
  StyleSheet.create({
    screen: { flex: 1, backgroundColor: c.paper },
    masthead: {
      paddingHorizontal: SPACE.lg,
      paddingBottom: SPACE.sm,
      borderBottomWidth: StyleSheet.hairlineWidth,
      borderBottomColor: c.rule,
    },
    mastheadTop: { flexDirection: "row-reverse", alignItems: "baseline", gap: SPACE.md },
    wordmark: { fontFamily: FONTS.arabicBold, fontSize: 26, color: c.madder },
    wordmarkLatin: { fontSize: 10, letterSpacing: 3, color: c.inkFaint },
    iconBtn: { minWidth: 44, minHeight: 44, alignItems: "center", justifyContent: "center" },
    iconGlyph: { fontSize: 18, color: c.inkFaint },

    searchRow: {
      flexDirection: "row-reverse",
      alignItems: "center",
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
      backgroundColor: c.paperRaised,
      paddingHorizontal: SPACE.md,
      marginTop: SPACE.sm,
    },
    input: {
      flex: 1,
      minHeight: 46,
      fontFamily: FONTS.arabic,
      // 20 rather than 16: vocalized naskh needs the size, and anything under 16
      // triggers zoom-on-focus behaviour on iOS web builds.
      fontSize: 20,
      color: c.ink,
      textAlign: "right",
      writingDirection: "rtl",
    },
    clear: { minWidth: 44, minHeight: 44, alignItems: "center", justifyContent: "center" },
    clearGlyph: { fontSize: 16, color: c.inkFaint },

    modes: {
      flexDirection: "row-reverse",
      marginTop: SPACE.sm,
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
      overflow: "hidden",
    },
    mode: { flex: 1, minHeight: 44, alignItems: "center", justifyContent: "center" },
    modeOn: { backgroundColor: c.madder },
    modeText: { fontSize: 14, color: c.inkSoft },
    modeTextOn: { color: c.paperRaised },

    chipRow: { marginTop: SPACE.sm },
    chipRowInner: { flexDirection: "row-reverse", gap: SPACE.sm, paddingVertical: 2 },
    chip: {
      flexDirection: "row-reverse",
      alignItems: "center",
      gap: SPACE.sm,
      minHeight: 44,
      paddingHorizontal: SPACE.md,
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 999,
    },
    chipOn: { borderColor: c.madder, backgroundColor: c.paperSunk },
    // Signalled with a dashed border, not opacity: this is an enabled control and
    // fading it drove the label to 2.5:1 in the web client.
    chipUnattested: { borderStyle: "dashed" },
    chipText: { fontFamily: FONTS.arabic, fontSize: 16, color: c.inkSoft },
    chipTextOn: { color: c.madder },
    chipMeta: { fontSize: 10, color: c.inkFaint },

    results: { paddingHorizontal: SPACE.lg, paddingBottom: SPACE.xxl * 2 },
    resultBar: {
      flexDirection: "row-reverse",
      alignItems: "baseline",
      paddingVertical: SPACE.md,
      borderBottomWidth: StyleSheet.hairlineWidth,
      borderBottomColor: c.rule,
    },
    resultCount: { fontSize: 12, color: c.inkFaint },
    resultMeta: { fontSize: 12, color: c.inkFaint, writingDirection: "ltr" },

    note: { paddingVertical: SPACE.xxl, alignItems: "center", gap: SPACE.sm },
    glyph: { fontFamily: FONTS.arabic, fontSize: 44, color: c.ruleStrong },
    noteText: { fontSize: 15, color: c.inkFaint, textAlign: "center" },
    noteHint: { fontSize: 12, color: c.inkFaint, textAlign: "center" },
  });
