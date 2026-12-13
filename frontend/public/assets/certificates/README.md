# Studio weekly certificate artwork

`studio-weekly-reference.png` is extracted from the owner's approved single-page PDF reference. Source SHA-256: `5155f2d2be5e2d6a97c40fc0a504dec487d0bc563580001333b2040173adeaa7`.

The PDF contains one flattened 2694 × 1908 JPEG, no editable text and no embedded text fonts. The horse, bird, crest, borders, ornaments, heading and background are retained at that original resolution. Only six replaceable text areas were cleared to the sampled ivory `#f9f6ed`; the source learner name, course title, date and certificate number are not present in this shipped image. Every pixel outside those areas is unchanged from the decoded original image.

The React Studio renderer overlays verified canonical certificate fields and weekly wording. Georgia and Arial are the closest matched installed fonts; the PDF cannot establish the exact original font provenance. Static original typography remains part of the extracted artwork. No replacement artwork or AI-generated images are used.

`certificateFonts.css` prefers local Georgia/Arial. For devices without these faces, it uses bundled Gelasio/Arimo from the official [Google Fonts repository](https://github.com/google/fonts/tree/main/ofl). The original font files and their SIL Open Font Licenses are included here. [Gelasio's authors document its Georgia metric compatibility](https://github.com/SorkinType/Gelasio). Font sources: `ofl/gelasio/Gelasio[wght].ttf` and `ofl/arimo/Arimo[wght].ttf`. There is no runtime font CDN request. The PDF rasterizes the same loaded faces as its on-screen preview.

The PDF page ratio is 1123:794. Screen and downloaded certificates share the same renderer. The artwork is opted into by Studio weekly certificates only; existing default/Tab certificate presentation is unchanged.
