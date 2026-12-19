import { useState } from "react";
import { errorText } from "./api";
import { navigate } from "./router";

/** Open the chat that ``start`` gives, on the page at ``home``, or say why it can't be opened. */
export function useOpenChat(start: () => Promise<{ chat: string }>, home: "/buddy" | "/review") {
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");
  const open = async () => {
    setOpening(true);
    setError("");
    try {
      navigate(`${home}/${(await start()).chat}`);
    } catch (problem) {
      setError(errorText(problem));
      setOpening(false);
    }
  };
  return { opening, error, open: () => void open() };
}
