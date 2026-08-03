import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from "react-native";
import {
  ApiError,
  getEntry,
  translate,
  type DictionaryGroup,
  type EntryHit,
  type Lang,
} from "../lib/api";
import { ar, isolate } from "../lib/text";
import { useUrduFont } from "../lib/urduFont";
import {
  ENTRY_FONT_SIZE,
  ENTRY_LINE_HEIGHT,
  FONTS,
  SPACE,
  URDU_LINE_HEIGHT,
  type Palette,
} from "../lib/theme";

/** Bodies longer than this open collapsed. Lisan's كتب article is 11,820 characters. */
const COLLAPSE_OVER = 700;

function folio(entry: EntryHit): string {
  const parts: string[] = [];
  if (entry.vol) parts.push(`ج ${ar(Number(entry.vol))}`);
  if (entry.page != null) parts.push(`ص ${ar(entry.page)}`);
  // The printed page is nullable in the source; the logical page never is.
  if (!parts.length) parts.push(`§${ar(entry.logical_page)}`);
  return parts.join(" · ");
}

function Entry({
  entry,
  lang,
  c,
  collapsedLines,
}: {
  entry: EntryHit;
  lang: Lang;
  c: Palette;
  collapsedLines: number;
}) {
  const [full, setFull] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [bodyError, setBodyError] = useState<string | null>(null);
  // `null` means "never started"; `""` means "started, no tokens yet". Collapsing the
  // two into `""` meant the render guard treated a failed translation as an unstarted
  // one and unmounted the panel — error included — before it could be painted.
  const [translation, setTranslation] = useState<string | null>(null);
  const [translationError, setTranslationError] = useState<string | null>(null);
  const [translationWarning, setTranslationWarning] = useState<string | null>(null);
  const [translating, setTranslating] = useState(false);
  const [cached, setCached] = useState(false);
  const [clipped, setClipped] = useState(false);

  const streamAbort = useRef<AbortController | null>(null);
  const bodyAbort = useRef<AbortController | null>(null);
  const urduReady = useUrduFont(lang === "ur");

  useEffect(
    () => () => {
      // A translation runs for ~60s. Left open when the reader searches away it holds
      // a connection and keeps writing into a dead component. Aborting is also what
      // makes the `signal.aborted` guards below sufficient on their own — an `alive`
      // ref would go false here and never re-arm, bricking every row on a remount.
      streamAbort.current?.abort();
      bodyAbort.current?.abort();
    },
    [],
  );

  // A translation belongs to the language it was produced in; relabelling it would
  // declare English prose as Urdu and render it RTL in Nastaliq. The live stream has to
  // be torn down too — resetting the text alone left English deltas appending into a
  // panel now titled اردو, which is exactly the outcome this guard exists to prevent.
  useEffect(() => {
    streamAbort.current?.abort();
    streamAbort.current = null;
    setTranslating(false);
    setTranslation(null);
    setCached(false);
    setTranslationError(null);
    setTranslationWarning(null);
  }, [lang]);

  // The server sends a 320-character preview and the true length separately, so whether
  // there is more to show is known without measuring anything. `onTextLayout` is not
  // implemented by react-native-web at all, and on a wide screen a 320-character
  // preview does not reach the line clamp, so the measured latch never fired for
  // entries between the preview length and COLLAPSE_OVER — they rendered cut off
  // mid-word with no control to open them.
  const hasMore = entry.body_chars > entry.preview.length;
  const long = entry.body_chars > COLLAPSE_OVER;
  const text = open && full ? full : entry.preview;

  const toggle = useCallback(async () => {
    if (open) {
      setOpen(false);
      return;
    }
    if (full) {
      setOpen(true);
      return;
    }
    setBusy(true);
    setBodyError(null);
    bodyAbort.current?.abort();
    const ac = new AbortController();
    bodyAbort.current = ac;
    try {
      // Search returns a 320-character preview; the article needs its own fetch.
      const data = await getEntry(entry.id, ac.signal);
      if (ac.signal.aborted) return;
      setFull(data.body);
      setOpen(true);
    } catch (e) {
      if (ac.signal.aborted) return;
      setBodyError(e instanceof ApiError ? e.message : "تعذر تحميل المدخل كاملًا");
    } finally {
      if (!ac.signal.aborted) setBusy(false);
    }
  }, [open, full, entry.id]);

  const onTranslate = useCallback(async () => {
    // While a stream is running the button is the only way to stop it: without a cancel
    // affordance and with no client timeout, a wedged translation could be escaped only
    // by searching away or restarting.
    if (translating) {
      streamAbort.current?.abort();
      streamAbort.current = null;
      setTranslating(false);
      return;
    }
    setTranslating(true);
    setTranslationError(null);
    setTranslationWarning(null);
    setTranslation("");
    setCached(false);
    streamAbort.current?.abort();
    const ac = new AbortController();
    streamAbort.current = ac;
    try {
      await translate(
        entry.id,
        lang,
        (e) => {
          if (ac.signal.aborted) return;
          switch (e.type) {
            case "cached":
              setTranslation(e.text);
              setCached(true);
              break;
            case "delta":
              setTranslation((prev) => (prev ?? "") + e.text);
              break;
            case "warning":
              // Not an error: the stream is healthy and more text is still coming.
              setTranslationWarning(e.message);
              break;
            case "error":
              setTranslationError(e.message);
              setTranslating(false); // terminal — the server stops after emitting it
              break;
            case "done":
              // A translation that stopped short is still worth reading, but it must
              // not look like the finished article — the entry continues past it.
              if (e.complete === false) {
                setTranslationWarning(
                  "الترجمة ناقصة — لم تكتمل المادة · partial: the entry continues beyond this",
                );
              }
              setTranslating(false);
              break;
          }
        },
        ac.signal,
      );
    } catch (e) {
      if (ac.signal.aborted) return;
      setTranslationError(e instanceof Error ? e.message : "تعذرت الترجمة");
    } finally {
      if (!ac.signal.aborted) setTranslating(false);
    }
  }, [entry.id, lang, translating]);

  const s = styles(c);
  const showPanel = translation !== null || translating || translationError !== null;
  return (
    <View style={s.entry}>
      <View style={s.entryHead}>
        <Text style={s.headword}>{entry.headword}</Text>
        {entry.breadcrumb ? <Text style={s.crumb}>{entry.breadcrumb}</Text> : null}
        <Text style={s.folio}>{folio(entry)}</Text>
      </View>

      <Text
        style={s.body}
        numberOfLines={open ? undefined : collapsedLines}
        // Kept only as a refinement for the case where a preview shorter than the whole
        // article still overflows the clamp; `hasMore` is the load-bearing test.
        onTextLayout={(e) => {
          if (!open && e.nativeEvent.lines.length >= collapsedLines) setClipped(true);
        }}
        selectable
      >
        {text}
      </Text>

      <View style={s.actions}>
        {hasMore || long || clipped || open ? (
          <Pressable
            style={s.action}
            onPress={toggle}
            disabled={busy}
            accessibilityRole="button"
            accessibilityState={{ expanded: open, disabled: busy }}
          >
            {busy ? (
              <ActivityIndicator size="small" color={c.inkSoft} />
            ) : (
              <Text style={s.actionText}>
                {open ? "اطوِ" : `اعرض كاملًا · ${ar(entry.body_chars)} حرفًا`}
              </Text>
            )}
          </Pressable>
        ) : null}

        <Pressable
          style={[s.action, s.actionPrimary]}
          onPress={onTranslate}
          accessibilityRole="button"
        >
          <Text style={[s.actionText, s.actionTextPrimary]}>
            {translating
              ? "أوقف · Stop"
              : lang === "ur"
                ? "ترجمہ"
                : "Translate"}
          </Text>
        </Pressable>
      </View>

      {bodyError ? (
        <Text style={s.error} accessibilityRole="alert">
          {bodyError}
        </Text>
      ) : null}

      {showPanel ? (
        <View style={s.translation}>
          <View style={s.translationHead}>
            <Text style={s.translationLabel}>{lang === "en" ? "ENGLISH" : "اردو"}</Text>
            {cached ? <Text style={s.badge}>محفوظ</Text> : null}
            {translating ? <ActivityIndicator size="small" color={c.ochre} /> : null}
          </View>
          {translationError ? (
            <Text style={s.error} accessibilityRole="alert">
              {translationError}
            </Text>
          ) : null}
          {translationWarning ? <Text style={s.warning}>{translationWarning}</Text> : null}
          {translation ? (
            <Text
              style={[
                lang === "ur" ? s.translationUr : s.translationEn,
                lang === "ur" && !urduReady && s.translationUrFallback,
              ]}
              selectable
            >
              {translation}
            </Text>
          ) : translating ? (
            <Text style={s.hint}>
              {`الترجمة قيد الإنشاء… ${isolate("first tokens can take up to a minute.")}`}
            </Text>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

export function DictionaryCard({
  group,
  lang,
  c,
  collapsedLines = 8,
}: {
  group: DictionaryGroup;
  lang: Lang;
  c: Palette;
  collapsedLines?: number;
}) {
  const s = styles(c);
  return (
    <View style={s.card}>
      <View style={s.node} />
      <Text style={s.title}>{group.title_ar}</Text>
      <View style={s.byline}>
        <Text style={s.author}>{group.author}</Text>
        {group.died_hijri != null ? (
          <Text style={s.died}>ت {ar(group.died_hijri)} هـ</Text>
        ) : null}
        <Text style={s.titleEn}>{isolate(group.title_en)}</Text>
      </View>
      {group.truncated ? (
        <Text style={s.died}>
          عرض {ar((group.entries ?? []).length)} من {ar(group.matched)}
        </Text>
      ) : null}

      {(group.entries ?? []).map((e) => (
        <Entry key={e.id} entry={e} lang={lang} c={c} collapsedLines={collapsedLines} />
      ))}
    </View>
  );
}

const styles = (c: Palette) =>
  StyleSheet.create({
    card: {
      paddingVertical: SPACE.xl,
      // The gutter and its spine node belong at the START of an RTL line. `left` and
      // `paddingLeft` are physical in React Native and stay physical with or without
      // forceRTL, so they sat at the far END of every line — on a tablet, 715px from
      // the headword they are supposed to anchor.
      paddingRight: SPACE.xl,
      borderBottomWidth: StyleSheet.hairlineWidth,
      borderBottomColor: c.rule,
    },
    // The chronological spine's node, so the eye reads the cards as a sequence.
    node: {
      position: "absolute",
      right: 0,
      top: SPACE.xl + 6,
      width: 9,
      height: 9,
      borderRadius: 5,
      borderWidth: 1.5,
      borderColor: c.ochre,
      backgroundColor: c.paper,
    },
    title: {
      fontFamily: FONTS.arabicBold,
      fontSize: 22,
      color: c.ink,
      textAlign: "right",
      writingDirection: "rtl",
    },
    byline: { flexDirection: "row-reverse", flexWrap: "wrap", gap: SPACE.sm, marginTop: 2 },
    author: { fontFamily: FONTS.arabic, fontSize: 15, color: c.inkSoft },
    died: { fontSize: 12, color: c.inkFaint },
    titleEn: { fontSize: 12, color: c.inkFaint },

    entry: {
      marginTop: SPACE.lg,
      paddingTop: SPACE.md,
      borderTopWidth: StyleSheet.hairlineWidth,
      borderTopColor: c.ruleStrong,
    },
    entryHead: {
      flexDirection: "row-reverse",
      flexWrap: "wrap",
      alignItems: "baseline",
      gap: SPACE.md,
      marginBottom: SPACE.sm,
    },
    headword: { fontFamily: FONTS.arabicBold, fontSize: 21, color: c.madder },
    crumb: { fontFamily: FONTS.arabic, fontSize: 14, color: c.inkFaint },
    folio: { fontSize: 11, color: c.inkFaint },

    body: {
      fontFamily: FONTS.arabic,
      fontSize: ENTRY_FONT_SIZE,
      lineHeight: ENTRY_FONT_SIZE * ENTRY_LINE_HEIGHT,
      color: c.ink,
      textAlign: "right",
      writingDirection: "rtl",
    },

    actions: { flexDirection: "row-reverse", flexWrap: "wrap", gap: SPACE.sm, marginTop: SPACE.md },
    action: {
      minHeight: 44,
      justifyContent: "center",
      paddingHorizontal: SPACE.md,
      borderWidth: 1,
      borderColor: c.controlBorder,
      borderRadius: 3,
    },
    actionPrimary: { borderColor: c.madder },
    actionText: { fontSize: 13, color: c.inkSoft },
    actionTextPrimary: { color: c.madder },

    error: { fontSize: 13, color: c.madder, marginTop: SPACE.sm, textAlign: "right" },
    // A warning is not a failure — the stream is still running — so it must not read
    // like one. Ochre rather than madder, and no alert role.
    warning: { fontSize: 13, color: c.ochre, marginTop: SPACE.sm, textAlign: "right" },
    hint: { fontSize: 13, color: c.inkFaint, textAlign: "right" },

    translation: {
      marginTop: SPACE.lg,
      padding: SPACE.lg,
      backgroundColor: c.paperSunk,
      borderRightWidth: 2,
      borderRightColor: c.ochre,
      borderRadius: 3,
    },
    translationHead: { flexDirection: "row-reverse", alignItems: "center", gap: SPACE.sm },
    translationLabel: { fontSize: 11, letterSpacing: 1.5, color: c.inkFaint },
    badge: {
      fontSize: 10,
      // Ochre on paperSunk is 3.21:1 — below the 4.5:1 this size needs. The ochre stays
      // as the border, which is decoration and not held to the text ratio.
      color: c.inkSoft,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: c.ochre,
      borderRadius: 999,
      paddingHorizontal: SPACE.sm,
      paddingVertical: 1,
    },
    translationEn: {
      marginTop: SPACE.sm,
      fontSize: 15,
      lineHeight: 24,
      color: c.ink,
      textAlign: "left",
      writingDirection: "ltr",
    },
    translationUr: {
      marginTop: SPACE.sm,
      fontFamily: FONTS.urdu,
      fontSize: 16,
      lineHeight: 16 * URDU_LINE_HEIGHT,
      color: c.ink,
      textAlign: "right",
      writingDirection: "rtl",
    },
    // Nastaliq loads on demand; until it arrives the system face needs its own metrics
    // rather than Nastaliq's very tall line box.
    translationUrFallback: { fontFamily: undefined, lineHeight: 30 },
  });
