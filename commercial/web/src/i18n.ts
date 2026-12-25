import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./locales/en.json";
import es from "./locales/es-UY.json";

function apply(language: string) {
  document.documentElement.lang = language;
  document.title = i18n.t("title");
}
void i18n
  .use(initReactI18next)
  .init({
    resources: { en: { translation: en }, "es-UY": { translation: es } },
    fallbackLng: "en",
    lng:
      localStorage.getItem("language") ??
      (navigator.language.startsWith("es") ? "es-UY" : "en"),
    interpolation: { escapeValue: false },
  })
  .then(() => apply(i18n.language));
i18n.on("languageChanged", (language) => {
  localStorage.setItem("language", language);
  apply(language);
});
export default i18n;
