#include <QApplication>
#include <QFile>
#include <QDir>
#include <QFontDatabase>
#include "ui/MainWindow.h"
#ifndef CHATAPP_CLASSIC_ONLY
#include "ui/WebShellWindow.h"
#endif
#include "utils/Settings.h"

int main(int argc, char *argv[])
{
    // Qt WebEngine shares OpenGL contexts with the widget stack.
    QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);

    QApplication app(argc, argv);
    app.setApplicationName("ChatApp");
    app.setOrganizationName("net_fix.co");
    app.setApplicationVersion("1.1.0");

    // Set default font
    QFont font("Segoe UI", Settings::instance().fontSize());
    font.setHintingPreference(QFont::PreferFullHinting);
    app.setFont(font);

    // Load stylesheet
    QFile styleFile(":/resources/styles.qss");
    if (styleFile.open(QFile::ReadOnly | QFile::Text)) {
        app.setStyleSheet(QString::fromUtf8(styleFile.readAll()));
        styleFile.close();
    }

    // The desktop app now opens the same interface as the web version.
    // The classic native UI is one click away (Interface menu) and can be
    // forced with --classic; --web forces the web shell.
    const QStringList args = app.arguments();

#ifdef CHATAPP_CLASSIC_ONLY
    Q_UNUSED(args);
    MainWindow window;
    window.show();
#else
    if (args.contains("--classic")) {
        UiSwitch::setClassicPreferred(true);
        UiSwitch::showClassic();
    } else if (args.contains("--web")) {
        UiSwitch::setClassicPreferred(false);
        UiSwitch::showWeb();
    } else if (UiSwitch::classicPreferred()) {
        UiSwitch::showClassic();
    } else {
        UiSwitch::showWeb();
    }
#endif

    return app.exec();
}
