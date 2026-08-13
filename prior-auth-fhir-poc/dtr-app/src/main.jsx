import ReactDOM from "react-dom/client";
import App from "./App.jsx";
import "./index.css";

// Not wrapped in React.StrictMode: its dev-only double-invoke of effects would fire the
// OAuth code exchange twice against a single-use authorization code (see App.jsx).
ReactDOM.createRoot(document.getElementById("root")).render(<App />);
