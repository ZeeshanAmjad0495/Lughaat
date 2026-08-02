import { Component, type ReactNode } from "react";
import { Appearance, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { DARK, FONTS, LIGHT, SPACE, type Palette } from "../lib/theme";

/**
 * Last line of defence around the whole tree.
 *
 * Without one, a single unexpected field in a server response takes the entire app
 * with it: on the web target the root element is emptied to zero DOM — no search box,
 * no way back — and in a native release build an uncaught render error reaches React
 * Native's fatal handler and terminates the process. Neither leaves the reader
 * anything to do but restart.
 *
 * The individual `?? []` guards in App and DictionaryCard are the first line and stop
 * ordinary schema drift from getting this far; this catches everything they don't
 * anticipate. Retry remounts the subtree, which is enough because the app holds no
 * corrupted state of its own — the bad value came from the network.
 */
interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error) {
    // No crash reporter in a personal build; the console is where this is read from.
    console.error("Lughat crashed:", error);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;

    const c: Palette = Appearance.getColorScheme() === "dark" ? DARK : LIGHT;
    const s = styles(c);
    return (
      <View style={s.screen}>
        <ScrollView contentContainerStyle={s.inner}>
          <Text style={s.glyph}>؟</Text>
          <Text style={s.title}>تعطّل التطبيق</Text>
          <Text style={s.body}>
            Something in the last response was not what the app expected.
          </Text>
          <Text style={s.detail} selectable>
            {error.message || String(error)}
          </Text>
          <Pressable
            style={s.retry}
            onPress={() => this.setState({ error: null })}
            accessibilityRole="button"
          >
            <Text style={s.retryText}>أعد المحاولة · Try again</Text>
          </Pressable>
        </ScrollView>
      </View>
    );
  }
}

const styles = (c: Palette) =>
  StyleSheet.create({
    screen: { flex: 1, backgroundColor: c.paper },
    inner: { padding: SPACE.xl, paddingTop: SPACE.xxl * 2, alignItems: "center", gap: SPACE.md },
    glyph: { fontFamily: FONTS.arabic, fontSize: 44, color: c.ruleStrong },
    title: { fontFamily: FONTS.arabicBold, fontSize: 22, color: c.madder, textAlign: "center" },
    body: { fontSize: 15, color: c.inkSoft, textAlign: "center" },
    detail: {
      fontSize: 12,
      color: c.inkFaint,
      textAlign: "center",
      marginTop: SPACE.sm,
    },
    retry: {
      marginTop: SPACE.xl,
      minHeight: 44,
      justifyContent: "center",
      paddingHorizontal: SPACE.xl,
      borderWidth: 1,
      borderColor: c.madder,
      borderRadius: 3,
    },
    retryText: { fontSize: 15, color: c.madder },
  });
