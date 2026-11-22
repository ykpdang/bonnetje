import { setupWorker } from "msw/browser";
import { generateDataset } from "./generate";
import { handlers, makeDb } from "./handlers";

export const worker = setupWorker(...handlers(makeDb(generateDataset(1))));
