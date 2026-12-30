/** Work that starts before it shows on screen (a file being read, a list being written): no refresh reloads the page until it is over. */
let under = 0;

export async function holding<T>(work: Promise<T>): Promise<T> {
  under++;
  try {
    return await work;
  } finally {
    under--;
  }
}

export const isHeld = (): boolean => under > 0;
