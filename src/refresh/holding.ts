/** Work that starts before it shows on screen (a file being read, a list being written): no refresh reloads the page until it is over. */

/** The end of the work is on screen by then: React draws in a later task, and a large analysis is read in between. */
const SHOWN_MS = 100;

let under = 0;

export async function holding<T>(work: Promise<T>): Promise<T> {
  under++;
  try {
    return await work;
  } finally {
    // Two timers in a row: the first may expire while the page is busy reading the result, the second starts after that.
    setTimeout(() => setTimeout(() => void under--, SHOWN_MS), 0);
  }
}

export const isHeld = (): boolean => under > 0;
