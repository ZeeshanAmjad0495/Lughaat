import { SafeAreaProvider } from "react-native-safe-area-context";
import App from "../App";
import { ErrorBoundary } from "./components/ErrorBoundary";

/**
 * Composition root. The error boundary has to sit OUTSIDE `App` — a boundary can only
 * catch what its children throw, and a crash during `App`'s own render is exactly the
 * case that blanked the screen.
 */
export default function Root() {
  return (
    <SafeAreaProvider>
      <ErrorBoundary>
        <App />
      </ErrorBoundary>
    </SafeAreaProvider>
  );
}
