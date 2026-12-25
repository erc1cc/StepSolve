/**
 * The math palette's templates. `insert` goes into the field with MathLive's `#?`
 * placeholders (the cursor lands in the first one); `face` is how the button looks.
 */

export type Template = {
  name: string;
  face: string;
  insert: string;
  /** Matrices and cases stand taller than a key: draw them smaller. */
  tall?: boolean;
};
export type Group = { name: string; items: Template[] };

const BOX = "\\square";

export const PALETTE: Group[] = [
  {
    name: "Calculus",
    items: [
      { name: "Integral", face: `\\int ${BOX}\\,dx`, insert: "\\int #?\\,dx" },
      { name: "Definite integral", face: `\\int_a^b ${BOX}\\,dx`, insert: "\\int_{#?}^{#?} #?\\,dx" },
      {
        name: "Double integral",
        face: `\\int\\!\\!\\int ${BOX}\\,dy\\,dx`,
        insert: "\\int_{#?}^{#?}\\int_{#?}^{#?} #?\\,dy\\,dx",
      },
      { name: "Derivative", face: `\\frac{d}{dx} ${BOX}`, insert: "\\frac{d}{dx} #?" },
      { name: "Limit", face: `\\lim_{x\\to a} ${BOX}`, insert: "\\lim_{x\\to #?} #?" },
    ],
  },
  {
    name: "Algebra",
    items: [
      { name: "Fraction", face: `\\frac{${BOX}}{${BOX}}`, insert: "\\frac{#?}{#?}" },
      { name: "Square root", face: `\\sqrt{${BOX}}`, insert: "\\sqrt{#?}" },
      { name: "Power", face: `${BOX}^{${BOX}}`, insert: "#?^{#?}" },
      { name: "Pi", face: "\\pi", insert: "\\pi" },
      {
        name: "System of equations",
        face: `\\begin{cases}${BOX}\\\\${BOX}\\end{cases}`,
        insert: "\\begin{cases}#?\\\\#?\\end{cases}",
        tall: true,
      },
    ],
  },
  {
    name: "Linear algebra",
    items: [
      {
        name: "2 by 2 matrix",
        face: "\\begin{pmatrix}a&b\\\\c&d\\end{pmatrix}",
        insert: "\\begin{pmatrix}#?&#?\\\\#?&#?\\end{pmatrix}",
        tall: true,
      },
      {
        name: "3 by 3 matrix",
        face: "\\begin{pmatrix}\\cdot&\\cdot&\\cdot\\\\\\cdot&\\cdot&\\cdot\\\\\\cdot&\\cdot&\\cdot\\end{pmatrix}",
        insert: "\\begin{pmatrix}#?&#?&#?\\\\#?&#?&#?\\\\#?&#?&#?\\end{pmatrix}",
        tall: true,
      },
      { name: "Determinant", face: `\\det ${BOX}`, insert: "\\det #?" },
      {
        name: "Eigenvalues",
        face: `\\operatorname{eig} ${BOX}`,
        insert: "\\operatorname{eigenvalues} #?",
      },
    ],
  },
];
