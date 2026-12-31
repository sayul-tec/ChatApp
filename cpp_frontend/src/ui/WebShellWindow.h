#ifndef WEBSHELLWINDOW_H
#define WEBSHELLWINDOW_H

#include <QMainWindow>
#include <QString>
#include <QStringList>
#include <memory>

class QWebEngineView;
class QWebEngineNotification;
class QStackedWidget;
class QLabel;
class QAction;
class QTimer;
class QSystemTrayIcon;
#ifdef Q_OS_WIN
struct ITaskbarList3;
#endif

// The web shell: shows the browser client (the same pages as
// <server>/web/) inside a native window, so the desktop app and the web
// version share one interface. Native extras live in the menu bar; the
// classic Qt interface stays one shortcut away (UiSwitch).
class WebShellWindow : public QMainWindow
{
    Q_OBJECT

public:
    explicit WebShellWindow(QWidget* parent = nullptr);
    ~WebShellWindow() override;

    QString baseUrl() const { return m_baseUrl; }
    QString webUrl() const { return m_webUrl; }

protected:
    void closeEvent(QCloseEvent* event) override;

private slots:
    void reloadPage();
    void onLoadFinished(bool ok);
    void onRenderTerminated();
    void openInBrowser();
    void zoomIn();
    void zoomOut();
    void zoomReset();
    void toggleFullScreen(bool on);
    void openDevTools();
    void showAbout();
    void handleF5();
    void toggleDeveloperMode();

private:
    void setupUi();
    void setupMenu();
    void applyServerOrigin();
    void loadOriginAt(int index);
    bool tryNextOrigin();
    void updateDevToolsAction();
    void showWebPage();
    void showErrorPage(const QString& detail);
    void presentNotification(std::unique_ptr<QWebEngineNotification> notification);
    void updateUnreadBadge(int count);
#ifdef Q_OS_WIN
    void setTaskbarOverlay(int count);
#endif

    QWebEngineView* m_view = nullptr;
    QWebEngineView* m_devTools = nullptr;
    QStackedWidget* m_stack = nullptr;
    QWidget* m_errorPage = nullptr;
    QLabel* m_errorDetail = nullptr;
    QTimer* m_retryTimer = nullptr;
    QTimer* m_f5Timer = nullptr;
    QAction* m_fullScreenAction = nullptr;
    QAction* m_alwaysOnTopAction = nullptr;
    QAction* m_f5Action = nullptr;
    QAction* m_devToolsAction = nullptr;
    QSystemTrayIcon* m_tray = nullptr;
    QWebEngineNotification* m_activeNotification = nullptr;
    QString m_baseUrl;   // e.g. https://something.srv.us
    QString m_webUrl;    // m_baseUrl + "/web/"
    QStringList m_origins;  // server.txt lines, in preference order
    int m_originIndex = 0;
    int m_f5Count = 0;
    int m_unreadBadge = 0;
    double m_zoom = 1.0;
#ifdef Q_OS_WIN
    ITaskbarList3* m_taskbar = nullptr;
    void* m_badgeIcon = nullptr;
    bool m_comInitialized = false;
#endif
};

// Small coordinator between the web shell and the classic interface.
// Both windows live in one process; the choice is remembered in QSettings
// so the next launch opens the same one.
namespace UiSwitch {
bool classicPreferred();
void setClassicPreferred(bool classic);
void showWeb(QWidget* from = nullptr);
void showClassic(QWidget* from = nullptr);
}

#endif // WEBSHELLWINDOW_H
