from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator


LANGUAGES = {
    "en_US": ("EN", "English"),
    "pt_BR": ("PT-BR", "Português (Brasil)"),
    "pt_PT": ("PT-PT", "Português (Portugal)"),
    "es_ES": ("ES", "Español"),
}
CATALOGS = Path(__file__).with_name("i18n")
translate = QCoreApplication.translate


def system_language(locale=None) -> str:
    locale = QLocale.system() if locale is None else locale
    for tag in locale.uiLanguages():
        language, _, region = tag.lower().replace("_", "-").partition("-")
        if language == "en":
            return "en_US"
        if language == "pt":
            return "pt_PT" if region.endswith("pt") else "pt_BR"
        if language == "es":
            return "es_ES"
    return "en_US"


def preference(settings) -> str:
    value = settings.value("locale/language", type=str)
    if value in LANGUAGES or value == "system":
        return value
    value = settings.value("locale/installer", type=str)
    return value if value in LANGUAGES else "system"


def install_language(app, requested):
    language = system_language() if requested == "system" else requested
    qt = QTranslator(app)
    catalog = QTranslator(app)
    if language != "en_US":
        if not catalog.load(str(CATALOGS / f"visalyt_{language}.qm")):
            language = "en_US"
        else:
            qt_catalog = {"es_ES": "qtbase_es", "pt_BR": "qtbase_pt_BR"}.get(language)
            if qt_catalog and qt.load(qt_catalog, QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
                app.installTranslator(qt)
            app.installTranslator(catalog)
    QLocale.setDefault(QLocale(language))
    return qt, catalog
