// How refs was started: by the desktop app or by the `refs` command (host.py). It
// decides what to say when refs has to be started again.

import { APP } from "./brand.js";

export const IN_APP = document.documentElement.dataset.host === "app";

export const RESTART = IN_APP ? `quit ${APP} and open it again` : "run <code>refs service restart</code> in Terminal";
