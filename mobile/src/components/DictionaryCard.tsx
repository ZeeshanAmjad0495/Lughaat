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
const COLLAPSED_LINES = 8;

/** Arabic-Indic digits, so a line never mixes numeral systems. */
const ar = (n: number) => n.toLocaleString("ar-EG");

function folio(entry: EntryHit): string {
  const parts: string[] = [];
  if (entry.vol) parts.push(`ج ${ar(Number(entry.vol))}`);
  if (entry.page != null) parts.push(`ص ${ar(entry.page)}`);
  // The printed page is nullable in the source; the logical page never is.
  if (!parts.length) parts.push(`§${ar(entry.logical_page)}`);
  return parts.join(" · ");
}

function Entry({ entry, lang, c }: { entry: EntryHit; lang: Lang; c: Palette }) {
  const [full, setFull] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [bodyError, setBodyError] = useState<string | null>(null);
  const [translation, setTranslation] = useState<string | null>(null);
  const [translationError, setTranslationError] = useState<string | null>(null);
  const [translating, setTranslating] = useState(false);
  const [cached, setCached] = useState(false);
  const [clipped, setClipped] = useState(false);

  const alive = useRef(true);
  const streamAbort = useRef<AbortController | null>(null);
  const bodyAbort = useRef<AbortController | null>(null);

  useEffect(
    () => () => {
      alive.current = false;
      // A translation runs for ~60s. Left open when the reader searches away it holds
      // a connection and keeps writing into a dead component.
      streamAbort.current?.abort();
      bodyAbort.current?.abort();
    },
    [],
  );

  // A translation belongs to the language it was produced in; relabelling it would
  // declare English prose as Urdu and render it RTL in Nastaliq.
  useEffect(() => {
    setTranslation(null);
    setCached(false);
    setTranslationError(null);
  }, [lang]);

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
      if (!alive.current || ac.signal.aborted) return;
      setFull(data.body);
      setOpen(true);
    } catch (e) {
      if (!alive.current || ac.signal.aborted) return;
      setBodyError(e instanceof ApiError ? e.message : "تعذر تحميل المدخل كاملًا");
    } finally {
      if (alive.current && !ac.signal.aborted) setBusy(false);
    }
  }, [open, full, entry.id]);

  const onTranslate = useCallback(async () => {
    setTranslating(true);
    setTranslationError(null);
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
          if (!alive.current || ac.signal.aborted) return;
          switch (e.type) {
            case "cached":
              setTranslation(e.text);
              setCached(true);
              break;
            case "delta":
              setTranslation((prev) => (prev ?? "") + e.text);
              break;
            case "warning":
            case "error":
              setTranslationError(e.message);
              break;
            case "done":
              setTranslating(false);
              break;
          }
        },
        ac.signal,
      );
    } catch (e) {
      if (!alive.current || ac.signal.aborted) return;
      setTranslationError(e instanceof Error ? e.message : "تعذرت الترجمة");
    } finally {
      if (alive.current && !ac.signal.aborted) setTranslating(false);
    }
  }, [entry.id, lang]);

  const s = styles(c);
  return (
    <View style={s.entry}>
      <View style={s.entryHead}>
        <Text style={s.headword}>{entry.headword}</Text>
        {entry.breadcrumb ? <Text style={s.crumb}>{entry.breadcrumb}</Text> : null}
        <Text style={s.folio}>{folio(entry)}</Text>
      </View>

      <Text
        style={s.body}
        numberOfLines={open ? undefined : COLLAPSED_LINES}
        // Measure rather than infer. `body_chars` counts the whole article but search
        // returns a 320-character preview, so a short entry can still be clipped while
        // a long one may not be. Latched: expanding removes the line limit, which would
        // otherwise report "not clipped" and delete the collapse control.
        onTextLayout={(e) => {
          if (!open && e.nativeEvent.lines.length >= COLLAPSED_LINES) setClipped(true);
        }}
        selectable
      >
        {text}
      </Text>

      <View style={s.actions}>
        {long || clipped || open ? (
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
          disabled={translating}
          accessibilityRole="button"
        >
          {translating && !translation ? (
            <ActivityIndicator size="small" color={c.madder} />
          ) : (
            <Text style={[s.actionText, s.actionTextPrimary]}>
              {lang === "ur" ? "ترجمہ" : "Translate"}
            </Text>
          )}
        </Pressable>
      </View>

      {bodyError ? (
        <Text style={s.error} accessibilityRole="alert">
          {bodyError}
        </Text>
      ) : null}

      {translation || translating ? (
        <View style={s.translation}>
          <View style={s.translationHead}>
            <Text style={s.translationLabel}>{lang === "en" ? "ENGLISH" : "اردو"}</Text>
            {cached ? <Text style={s.badge}>محفوظ</Text> : null}
          </View>
          {translationError ? (
            <Text style={s.error} accessibilityRole="alert">
              {translationError}
            </Text>
          ) : null}
          {translation ? (
            <Text style={lang === "ur" ? s.translationUr : s.translationEn} selectable>
              {translation}
            </Text>
          ) : (
            <Text style={s.hint}>
              الترجمة قيد الإنشاء… first tokens can take up to a minute.
            </Text>
          )}
        </View>
      ) : null}
    </View>
  );
}

export function DictionaryCard({
  group,
  lang,
  c,
}: {
  group: DictionaryGroup;
  lang: Lang;
  c: Palette;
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
        <Text style={s.titleEn}>{group.title_en}</Text>
      </View>
      {group.truncated ? (
        <Text style={s.died}>
          عرض {ar(group.entries.length)} من {ar(group.matched)}
        </Text>
      ) : null}

      {group.entries.map((e) => (
        <Entry key={e.id} entry={e} lang={lang} c={c} />
      ))}
    </View>
  );
}

const styles = (c: Palette) =>
  StyleSheet.create({
    card: {
      paddingVertical: SPACE.xl,
      paddingLeft: SPACE.xl,
      borderBottomWidth: StyleSheet.hairlineWidth,
      borderBottomColor: c.rule,
    },
    // The chronological spine's node, so the eye reads the cards as a sequence.
    node: {
      position: "absolute",
      left: 0,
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
    titleEn: { fontSize: 12, color: c.inkFaint, writingDirection: "ltr" },

    entry: {
      marginTop: SPACE.lg,
      paddingTop: SPACE.md,
      borderTopWidth: StyleSheet.hairlineWidth,
      borderTopColor: c.rule,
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
      color: c.ochre,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: c.rule,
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
  });
