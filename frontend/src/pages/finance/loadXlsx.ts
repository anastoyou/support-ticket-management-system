// The Excel library is large (about 1 MB), so it is not part of the main bundle: it is
// downloaded the first time someone exports an Excel file. Keeping it out of the main
// bundle also keeps that bundle under the PWA precache size limit (vite.config.ts).
// xlsx-js-style has the same API as 'xlsx' and can also write cell colours.
let xlsxPromise: Promise<typeof import('xlsx-js-style')> | null = null;

export const loadXlsx = () => {
  if (!xlsxPromise) {
    xlsxPromise = import('xlsx-js-style').catch(err => {
      xlsxPromise = null; // allow a retry, e.g. after the connection comes back
      throw err;
    });
  }
  return xlsxPromise;
};
