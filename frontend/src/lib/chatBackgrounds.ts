// A picture behind one conversation. It is this person's own choice, so it stays
// in this browser: nobody else sees it and it is never uploaded.
import { useEffect, useState } from 'react';
import { shrinkPicture } from './shrinkPicture';

const STORE = 'backgrounds';
const LONGEST_SIDE = 1600;
const changed = new Set<(key: string) => void>();

const done = <T,>(request: IDBRequest<T>) => new Promise<T>((resolve, reject) => {
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

async function store<T>(mode: 'readonly' | 'readwrite', request: (backgrounds: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const opening = indexedDB.open('kbc-chat', 1);
  opening.onupgradeneeded = () => opening.result.createObjectStore(STORE);
  const database = await done(opening);
  try {
    return await done(request(database.transaction(STORE, mode).objectStore(STORE)));
  } finally {
    database.close();
  }
}

/** `key` names the account and the conversation. */
export async function setBackground(key: string, file: File | null) {
  let picture: Blob | null = null;
  if (file) {
    try { picture = await shrinkPicture(file, LONGEST_SIDE); } catch { throw new Error('This picture could not be read. Choose a JPG, PNG or WebP picture.'); }
  }
  try {
    await store<unknown>('readwrite', backgrounds => (picture ? backgrounds.put(picture, key) : backgrounds.delete(key)));
  } catch {
    throw new Error('This browser could not save the picture.');
  }
  changed.forEach(tell => tell(key));
}

/** The address of the picture, or null. */
export function useBackground(key: string): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (typeof indexedDB === 'undefined') return;
    let current = true;
    let made: string | null = null;
    const show = async () => {
      const picture = await store<Blob | undefined>('readonly', backgrounds => backgrounds.get(key)).catch(() => undefined);
      if (!current) return;
      if (made) URL.revokeObjectURL(made);
      made = picture ? URL.createObjectURL(picture) : null;
      setUrl(made);
    };
    const tell = (other: string) => { if (other === key) void show(); };
    changed.add(tell);
    void show();
    return () => { current = false; changed.delete(tell); if (made) URL.revokeObjectURL(made); };
  }, [key]);
  return url;
}
