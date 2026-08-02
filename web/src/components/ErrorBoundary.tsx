import { Component, type ErrorInfo, type ReactNode } from "react";

/**
 * Last line of defence against a blank page.
 *
 * A single malformed value in localStorage used to crash the render on every load,
 * and because the crash removed the ✕ button there was no UI left to clear it — the
 * app was bricked until someone opened devtools. The stored keys are exactly the
 * recoverable state, so recovery is: show what happened, and offer to drop them.
 */
export class ErrorBoundary extends Component<
  { children: ReactNode },
  { error: Error | null }
> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Lughat crashed:", error, info.componentStack);
  }

  private reset = () => {
    for (const key of ["lughat.lastResult.v1", "lughat.settings.v1"]) {
      try {
        localStorage.removeItem(key);
      } catch {
        /* storage unavailable; the reload is still worth attempting */
      }
    }
    location.reload();
  };

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="shell">
        <div className="note note--error" role="alert">
          <div className="empty__glyph" lang="ar" aria-hidden="true">؟</div>
          حدث خطأ غير متوقع.
          <p className="note__hint ltr">{this.state.error.message}</p>
          <button className="action" onClick={this.reset} style={{ marginTop: "1rem" }}>
            امسح البيانات المحفوظة وأعد التحميل
          </button>
        </div>
      </div>
    );
  }
}
