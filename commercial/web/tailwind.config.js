const colors = Object.fromEntries(
  [
    "foreground",
    "background",
    "border",
    "muted",
    "accent",
    "input",
    "primary",
    "secondary",
    "selected",
    "ring",
    "destructive",
    "primary-foreground",
    "secondary-foreground",
    "selected-foreground",
    "muted-foreground",
    "accent-foreground",
    "secondary-highlight",
    "destructive-foreground",
  ].map((key) => [key, "hsl(var(--" + key + "))"]),
);
export default {
  darkMode: "class",
  content: [
    "./src/**/*.tsx",
    "../../web/src/components/ui/{input,button,table}.tsx",
  ],
  theme: {
    extend: {
      fontFamily: { sans: ["Inter", "sans-serif"] },
      colors: { ...colors, background_alt: "hsl(var(--background-alt))" },
    },
  },
};
