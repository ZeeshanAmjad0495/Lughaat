import * as Font from "expo-font";
import { useEffect, useState } from "react";
import { FONTS } from "./theme";

/**
 * Load Nastaliq the first time it is actually needed.
 *
 * NotoNastaliqUrdu is 515KB of the app's 1.25MB of fonts, and it has exactly one
 * consumer: the Urdu translation panel, which a reader reaches only by switching the
 * language and then waiting out a stream. Requiring it in `useFonts` made every cold
 * start on every device pay for a glyph most readers never see.
 *
 * The promise is module-level so a screen full of entry cards triggers one load, not
 * one per card. A failure is not fatal — the panel renders in the system font.
 */
let loading: Promise<void> | null = null;

export function useUrduFont(enabled: boolean): boolean {
  const [ready, setReady] = useState(() => Font.isLoaded(FONTS.urdu));

  useEffect(() => {
    if (!enabled || ready) return;
    let alive = true;
    loading ??= Font.loadAsync({
      [FONTS.urdu]: require("../../assets/fonts/NotoNastaliqUrdu-Regular.ttf"),
    });
    loading
      .then(() => {
        if (alive) setReady(true);
      })
      .catch(() => {
        loading = null; // let a later attempt retry rather than latching the failure
      });
    return () => {
      alive = false;
    };
  }, [enabled, ready]);

  return ready;
}
