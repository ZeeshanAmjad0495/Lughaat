import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StatusBar,
  StyleSheet,
  Text,
  TextInput,
  useColorScheme,
  useWindowDimensions,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useFonts } from "expo-font";
import {
  ApiError,
  defaultApiBase,
  getDictionaries,
  search,
  type Dictionary,
  type Lang,
  type Mode,
  type RootCandidate,
  type SearchResponse,
} from "./src/lib/api";
import {
  isDictionaryOn,
  reconcileDictionaries,
  toggleDictionary,
  useSettings,
} from "./src/lib/settings";
import { ar, arScore, isolate } from "./src/lib/text";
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

/**
 * Below this the masthead eats half the screen, so the reading column gets the space
 * back: measured at 320x568 the masthead is 39% empty and 49% with a root chip row,
 * leaving 1.5 lines of dictionary prose above the fold against an 8-line default.
 */
const SHORT_VIEWPORT = 700;

/** ~65 characters of 21px Amiri. Unbounded, a tablet renders 80+ per line. */
const MAX_MEASURE = 640;

/**
 * Horizontal chip row that opens on the highest-ranked chip.
 *
 * `row-reverse` puts item 0 at the far END of the content box while the scroll offset
 * starts at 0, so the top-scoring roots rendered off-screen and the tied 0.22
 * candidates filled the visible window — measured at 390px, قام/قوم/قهم all sat beyond
 * the right edge. React Native mirrors a horizontal ScrollView only when Yoga's layout
 * direction is RTL, and `direction: "rtl"` — the documented way to set that — is
 * rejected outright by react-native-web's style validator, which logs an error per
 * chip. Scrolling to the maximum offset lands on item 0 on both platforms instead,
 * with no platform branch and no invalid style.
 */
function ChipRow({ children, style }: { children: ReactNode; style: object }) {
  const ref = useRef<ScrollView>(null);
  return (
    <ScrollView
      ref={ref}
      horizontal
      showsHorizontalScrollIndicator={false}
      style={style}
      contentContainerStyle={chipRowInner}
      keyboardShouldPersistTaps="handled"
      onContentSizeChange={() => ref.current?.scrollToEnd({ animated: false })}
    >
      {children}
    </ScrollView>
  );
}

const chipRowInner = { flexDirection: "row-reverse", gap: SPACE.sm, paddingVertical: 2 } as const;

export default function App() {
  const fallbackApi = useMemo(defaultApiBase, []);
  const { settings, update, setSettings, loaded } = useSettings(fallbackApi);
  const scheme = useColorScheme();
  const { height: viewportHeight } = useWindowDimensions();
  const compact = viewportHeight < SHORT_VIEWPORT;

  // Amiri only. Nastaliq is 515KB that most readers never see a glyph of — it is
  // reachable only after switching to Urdu and waiting out a translation — so it loads
  // on demand in DictionaryCard rather than gating first render for everybody.
  const [fontsLoaded, fontError] = useFonts({
    [FONTS.arabic]: require("./assets/fonts/Amiri-Regular.ttf"),
    [FONTS.arabicBold]: require("./assets/fonts/Amiri-Bold.ttf"),
  });

  const [query, setQuery] = useState("");
  const [pinnedRoot, setPinnedRoot] = useState<string | null>(null);
  const [result, setResult] = useState<SearchResponse | null>(null);
  // Held separately from `result`: pinning rewrites the query to `جذر:x`, which the
  // server answers with explicit_root=true and no alternatives, so reading the chips
  // off the current result made pinning a one-way door with no way back to the others.
  const [rootChoices, setRootChoices] = useState<RootCandidate[]>([]);
  const [dictionaries, setDictionaries] = useState<Dictionary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const inFlight = useRef<AbortController | null>(null);
  const [retryTick, setRetryTick] = useState(0);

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
  }, [loaded, settings.apiBase, setSettings, retryTick]);

  const active = useMemo(
    () => (settings.dicts.length ? settings.dicts : undefined),
    [settings.dicts],
  );

  const run = useCallback(async (q: string, mode: Mode, dicts: string[] | undefined,
                                 prefetch: Lang) => {
    inFlight.current?.abort();
    const ac = new AbortController();
    inFlight.current = ac;
    setLoading(true);
    setError(null);
    try {
      // `prefetch` starts the server translating the top hits immediately, so pressing
      // Translate usually hits a warm cache instead of a cold minute-long generation.
      const data = await search({ q, mode, dicts, limit: 50, prefetch }, ac.signal);
      if (ac.signal.aborted) return;
      setResult(data);
      if (!data.explicit_root && data.mode === "root") setRootChoices(data.roots ?? []);
    } catch (e) {
      if (ac.signal.aborted) return;
      if (e instanceof ApiError) {
        // A reachable server that refused: the old results answer nothing now.
        setResult(null);
        setRootChoices([]);
        setError(e.message);
      } else {
        // Transport failure: keep whatever is on screen rather than blanking it. The
        // results stay rendered behind the banner below, which is what makes this
        // branch mean anything — previously it hid them just as thoroughly.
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
      // Deleting the query with Backspace has to clear the results, exactly as the ✕
      // does. Without this the previous word's articles stayed on screen under an empty
      // search box, which is the same defect the web client shipped with.
      setResult(null);
      setRootChoices([]);
      return;
    }
    const t = setTimeout(() => run(q, settings.mode, active, settings.lang), 250);
    return () => clearTimeout(t);
    // `settings.apiBase` is a real dependency: `run` reads the module-level base at call
    // time, so without it, correcting the address in Settings — which is precisely what
    // the error message tells the reader to do — never re-issues the search.
  }, [query, pinnedRoot, settings.mode, settings.lang, active, run, loaded, settings.apiBase, retryTick]);

  // A font that fails to decode must not cost the reader the app: `loaded` never turns
  // true on that path, so gating on it alone was an unrecoverable spinner with no
  // message and no timeout. The system Arabic fallback is worse-looking and readable.
  if (!fontsLoaded && !fontError) {
    return (
      <SafeAreaView style={s.screen} edges={["top", "left", "right"]}>
        <ActivityIndicator style={{ marginTop: 80 }} color={theme.madder} />
      </SafeAreaView>
    );
  }

  // Driven by `rootChoices`, not by the current result, so the alternatives survive
  // pinning — the row stays up and the pinned chip can be pressed again to unpin.
  const showRootChips = settings.mode === "root" && rootChoices.length > 1;

  return (
    <SafeAreaView style={s.screen} edges={["top", "left", "right"]}>
      <StatusBar barStyle={theme === DARK ? "light-content" : "dark-content"} />

      <View style={[s.masthead, compact && s.mastheadCompact]}>
        {/* On a short phone the wordmark row is a whole 44px band of chrome above a
            masthead that already eats half the screen, so it folds into the search row
            and the gear moves inside it. Measured 269px (47%) before, 225px after. */}
        {compact ? null : (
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
        )}

        <View style={[s.searchRow, compact && s.searchRowCompact]}>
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
                setRootChoices([]);
                setError(null);
              }}
              style={s.clear}
              accessibilityRole="button"
              accessibilityLabel="مسح"
            >
              <Text style={s.clearGlyph}>✕</Text>
            </Pressable>
          ) : null}
          {compact ? (
            <Pressable
              onPress={() => setShowSettings(true)}
              style={s.iconBtn}
              accessibilityRole="button"
              accessibilityLabel="الإعدادات"
            >
              <Text style={s.iconGlyph}>⚙</Text>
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
          <ChipRow style={s.chipRow}>
            {dictionaries.map((d) => {
              const on = isDictionaryOn(settings.dicts, d.slug);
              return (
                <Pressable
                  key={d.slug}
                  style={[s.chip, on && s.chipOn]}
                  onPress={() =>
                    // Updater form: two chips pressed in the same frame both apply,
                    // where reading `settings.dicts` from the closure lost the first.
                    update("dicts", (prev) =>
                      toggleDictionary(
                        prev.dicts,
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
          </ChipRow>
        ) : null}

        {showRootChips ? (
          <ChipRow style={s.chipRow}>
            {rootChoices.map((r) => {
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
                  <Text style={s.chipMeta}>
                    {typeof r.score === "number" ? arScore(r.score) : ""}
                  </Text>
                </Pressable>
              );
            })}
          </ChipRow>
        ) : null}
      </View>

      <ScrollView
        contentContainerStyle={s.results}
        keyboardDismissMode="on-drag"
        keyboardShouldPersistTaps="handled"
      >
        {loading ? (
          <ActivityIndicator color={theme.madder} style={{ marginTop: SPACE.xl }} />
        ) : null}

        {error ? (
          <View style={s.note}>
            <Text style={s.noteText}>
              {error === "TRANSPORT" ? "تعذر الوصول إلى الخادم." : error}
            </Text>
            <Text style={s.noteHint}>
              {isolate(`Set the API address in Settings. Currently ${settings.apiBase}.`)}
            </Text>
            <Pressable
              style={s.retry}
              onPress={() => setRetryTick((n) => n + 1)}
              accessibilityRole="button"
            >
              <Text style={s.retryText}>أعد المحاولة · Retry</Text>
            </Pressable>
          </View>
        ) : null}

        {/* Dimmed rather than unmounted while loading: blanking the list on every
            debounced keystroke made typing feel like the app kept losing the results. */}
        {result && result.matched === 0 && !error ? (
          <View style={[s.note, loading && s.stale]}>
            <Text style={s.glyph}>؟</Text>
            <Text style={s.noteText}>لا نتائج لـ {result.query}</Text>
          </View>
        ) : null}

        {result && result.matched > 0 ? (
          <View style={loading ? s.stale : undefined}>
            <View style={s.resultBar}>
              <Text style={s.resultCount}>
                {ar(result.returned ?? 0)}
                {result.truncated ? ` من ${ar(result.matched)}` : ""} نتيجة
              </Text>
              <View style={{ flex: 1 }} />
              <Text style={s.resultMeta}>{result.normalized}</Text>
            </View>
            {(result.groups ?? []).map((g) => (
              <DictionaryCard
                key={g.slug}
                group={g}
                lang={settings.lang}
                c={theme}
                collapsedLines={compact ? 5 : 8}
              />
            ))}
          </View>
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
    mastheadCompact: { paddingBottom: 2, paddingTop: SPACE.sm },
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
    searchRowCompact: { marginTop: 0, paddingLeft: 0 },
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

    results: {
      paddingHorizontal: SPACE.lg,
      paddingBottom: SPACE.xxl * 2,
      // The measure, not the window: 712px of 21px Amiri on a tablet is ~80 characters
      // per line, well past what the eye tracks back comfortably.
      maxWidth: MAX_MEASURE,
      width: "100%",
      alignSelf: "center",
    },
    stale: { opacity: 0.4 },
    resultBar: {
      flexDirection: "row-reverse",
      alignItems: "baseline",
      paddingVertical: SPACE.md,
      borderBottomWidth: StyleSheet.hairlineWidth,
      borderBottomColor: c.rule,
    },
    resultCount: { fontSize: 12, color: c.inkFaint },
    resultMeta: { fontSize: 12, color: c.inkFaint, textAlign: "left" },

    note: { paddingVertical: SPACE.xxl, alignItems: "center", gap: SPACE.sm },
    glyph: { fontFamily: FONTS.arabic, fontSize: 44, color: c.ruleStrong },
    noteText: { fontSize: 15, color: c.inkFaint, textAlign: "center" },
    noteHint: { fontSize: 12, color: c.inkFaint, textAlign: "center" },
    retry: {
      marginTop: SPACE.md,
      minHeight: 44,
      justifyContent: "center",
      paddingHorizontal: SPACE.xl,
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
    },
    retryText: { fontSize: 14, color: c.inkSoft },
  });
