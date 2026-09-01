import "./App.css";
import "./index.css";
import Dashboard from "./pages/Dashboard";
import { Toaster } from "sonner";
function App() {
  return (
    <>
      <Toaster />
      <Dashboard />;
    </>
  );
}

export default App;
