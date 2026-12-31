#include "WebShellWindow.h"

#include <QAction>
#include <QApplication>
#include <QCloseEvent>
#include <QContextMenuEvent>
#include <QDesktopServices>
#include <QDir>
#include <QEvent>
#include <QFont>
#include <QHideEvent>
#include <QShowEvent>
#include <QHBoxLayout>
#include <QIcon>
#include <QKeySequence>
#include <QLabel>
#include <QMenu>
#include <QMenuBar>
#include <QMessageBox>
#include <QPainter>
#include <QPixmap>
#include <QPointer>
#include <QPushButton>
#include <QRegularExpression>
#include <QSettings>
#include <QStackedWidget>
#include <QStatusBar>
#include <QSystemTrayIcon>
#include <QTimer>
#include <QUrl>
#include <QVBoxLayout>
#include <QWebEngineContextMenuRequest>
#include <QWebEngineFullScreenRequest>
#include <QWebEngineNotification>
#include <QWebEnginePage>
#include <QWebEnginePermission>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineView>

#ifdef Q_OS_WIN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <objbase.h>
#include <shobjidl.h>
#include <cstring>
#endif

#include "../network/ApiClient.h"
#include "../utils/Settings.h"
#include "MainWindow.h"

namespace {

QIcon makeAppIcon()
{
    QPixmap pm(64, 64);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor("#00e0ff"));
    p.drawRoundedRect(QRectF(0, 0, 64, 64), 16, 16);
    p.setPen(QColor("#0b1220"));
    QFont f = p.font();
    f.setBold(true);
    f.setPixelSize(36);
    p.setFont(f);
    p.drawText(pm.rect(), Qt::AlignCenter, "C");
    p.end();
    return QIcon(pm);
}

// Red Windows taskbar overlay. 1-99 gets the number; above 99 is only a dot,
// matching the web app's Badging API behaviour.
QPixmap makeBadgeOverlay(int count)
{
    QPixmap pm(32, 32);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(QPen(QColor("#ffffff"), 2));
    p.setBrush(QColor("#e11d48"));
    p.drawEllipse(QRectF(2, 2, 28, 28));
    if (count > 0 && count <= 99) {
        QFont f("Segoe UI");
        f.setBold(true);
        f.setPixelSize(count > 9 ? 15 : 19);
        p.setFont(f);
        p.setPen(QColor("#ffffff"));
        p.drawText(QRectF(1, 0, 30, 32), Qt::AlignCenter, QString::number(count));
    }
    p.end();
    return pm;
}

// Full app icon with the red badge in the corner, used by the tray icon.
QIcon makeBadgedIcon(int count)
{
    QPixmap pm = makeAppIcon().pixmap(64, 64);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(QPen(QColor("#080c13"), 3));
    p.setBrush(QColor("#e11d48"));
    p.drawEllipse(QRectF(37, 37, 26, 26));
    if (count > 0 && count <= 99) {
        QFont f("Segoe UI");
        f.setBold(true);
        f.setPixelSize(count > 9 ? 14 : 18);
        p.setFont(f);
        p.setPen(QColor("#ffffff"));
        p.drawText(QRectF(37, 36, 26, 27), Qt::AlignCenter, QString::number(count));
    }
    p.end();
    return QIcon(pm);
}

#ifdef Q_OS_WIN
HICON hiconFromPixmap(const QPixmap& source)
{
    QImage image = source.toImage().convertToFormat(QImage::Format_ARGB32);
    if (image.isNull()) return nullptr;
    const int width = image.width();
    const int height = image.height();
    BITMAPV5HEADER header = {};
    header.bV5Size = sizeof(BITMAPV5HEADER);
    header.bV5Width = width;
    header.bV5Height = -height; // top-down
    header.bV5Planes = 1;
    header.bV5BitCount = 32;
    header.bV5Compression = BI_BITFIELDS;
    header.bV5RedMask = 0x00FF0000;
    header.bV5GreenMask = 0x0000FF00;
    header.bV5BlueMask = 0x000000FF;
    header.bV5AlphaMask = 0xFF000000;
    HDC screen = GetDC(nullptr);
    void* bits = nullptr;
    HBITMAP color = CreateDIBSection(
        screen, reinterpret_cast<BITMAPINFO*>(&header), DIB_RGB_COLORS, &bits, nullptr, 0);
    ReleaseDC(nullptr, screen);
    if (!color || !bits) {
        if (color) DeleteObject(color);
        return nullptr;
    }
    const int rowBytes = width * 4;
    for (int y = 0; y < height; ++y) {
        std::memcpy(static_cast<unsigned char*>(bits) + y * rowBytes,
                    image.constScanLine(y), rowBytes);
    }
    HBITMAP mask = CreateBitmap(width, height, 1, 1, nullptr);
    ICONINFO info = {};
    info.fIcon = TRUE;
    info.hbmColor = color;
    info.hbmMask = mask;
    HICON icon = CreateIconIndirect(&info);
    DeleteObject(color);
    if (mask) DeleteObject(mask);
    return icon;
}
#endif

// Keeps the embedded app on our own origin: external links (http/https to
// other hosts, including target=_blank windows) open in the system browser
// instead of replacing the chat client.
class ShellPage : public QWebEnginePage
{
public:
    ShellPage(QWebEngineProfile* profile, const QUrl& appOrigin, QObject* parent = nullptr)
        : QWebEnginePage(profile, parent), m_appOrigin(appOrigin)
    {
    }

    // Developer mode can switch the embedded app from localhost to the LAN
    // origin; keep navigation/permission checks pointed at the new origin.
    void setAppOrigin(const QUrl& appOrigin) { m_appOrigin = appOrigin; }

protected:
    bool acceptNavigationRequest(const QUrl& url, NavigationType type, bool isMainFrame) override
    {
        if (isMainFrame && (url.scheme() == QLatin1String("http")
                            || url.scheme() == QLatin1String("https"))
            && !sameOrigin(url)) {
            QDesktopServices::openUrl(url);
            return false;
        }
        return QWebEnginePage::acceptNavigationRequest(url, type, isMainFrame);
    }

    QWebEnginePage* createWindow(WebWindowType) override
    {
        auto* page = new ShellPage(profile(), m_appOrigin);
        connect(page, &QWebEnginePage::urlChanged, page, [page](const QUrl& url) {
            if (url.isValid() && !url.isEmpty()) {
                QDesktopServices::openUrl(url);
                page->deleteLater();
            }
        });
        return page;
    }

private:
    bool sameOrigin(const QUrl& url) const
    {
        return url.scheme() == m_appOrigin.scheme()
            && url.host() == m_appOrigin.host()
            && url.port(-1) == m_appOrigin.port(-1);
    }

    QUrl m_appOrigin;
};

// Right-click: keep text editing (cut/copy/paste/select all, when they apply)
// and drop the browser chrome entries Chromium adds by default (reload page,
// save page as, view page source, print, inspect, ...).
class ShellView : public QWebEngineView
{
public:
    using QWebEngineView::QWebEngineView;

protected:
    void contextMenuEvent(QContextMenuEvent* event) override
    {
        QWebEnginePage* p = page();
        if (!p) {
            event->ignore();
            return;
        }

        // Only offer editing actions when they make sense: right-clicking
        // plain chat content should not pop up any browser menu.
        QWebEngineContextMenuRequest* request = lastContextMenuRequest();
        const bool editable = request && request->isContentEditable();
        const bool hasSelection = request && !request->selectedText().isEmpty();
        if (!editable && !hasSelection) {
            event->accept();
            return;
        }

        QMenu menu(this);
        const QWebEnginePage::WebAction ids[] = {
            QWebEnginePage::Cut,
            QWebEnginePage::Copy,
            QWebEnginePage::Paste,
            QWebEnginePage::SelectAll,
        };
        for (QWebEnginePage::WebAction id : ids) {
            QAction* action = p->action(id);
            if (action && action->isEnabled())
                menu.addAction(action);
        }

        if (!menu.isEmpty())
            menu.exec(event->globalPos());
        event->accept();
    }
};

// Qt's default profile is off-the-record: cookies and localStorage (the login
// session) would be lost on every restart, and service workers are disabled.
// A named profile keeps them under %APPDATA%\net_fix.co\ChatApp\QtWebEngine.
// It lives for the whole process; switching interfaces can create/destroy
// windows but must not create a second profile with the same storage name.
QWebEngineProfile* shellProfile()
{
    static QWebEngineProfile* profile = [] {
        auto* p = new QWebEngineProfile(QStringLiteral("ChatAppShell"));
        // Isolated test runners can keep cookies, cache and storage in a
        // throwaway directory instead of the real desktop profile.
        const QString profileRoot = qEnvironmentVariable("CHATAPP_PROFILE_ROOT");
        if (!profileRoot.isEmpty()) {
            const QString storage = QDir(profileRoot).filePath(QStringLiteral("storage"));
            const QString cache = QDir(profileRoot).filePath(QStringLiteral("cache"));
            QDir().mkpath(storage);
            QDir().mkpath(cache);
            p->setPersistentStoragePath(storage);
            p->setCachePath(cache);
        }
        return p;
    }();
    return profile;
}

QString uiModeValue()
{
    const QString overrideFile = qEnvironmentVariable("CHATAPP_SETTINGS_FILE");
    if (!overrideFile.isEmpty()) {
        QSettings s(overrideFile, QSettings::IniFormat);
        return s.value("ui_mode", "web").toString();
    }
    QSettings s("net_fix.co", "ChatApp");
    return s.value("ui_mode", "web").toString();
}

void writeUiModeValue(const QString& mode)
{
    const QString overrideFile = qEnvironmentVariable("CHATAPP_SETTINGS_FILE");
    if (!overrideFile.isEmpty()) {
        QSettings s(overrideFile, QSettings::IniFormat);
        s.setValue("ui_mode", mode);
        return;
    }
    QSettings s("net_fix.co", "ChatApp");
    s.setValue("ui_mode", mode);
}

WebShellWindow* g_webShell = nullptr;
QPointer<QWidget> g_classicWindow;

} // namespace

// ---------------------------------------------------------------- UiSwitch

bool UiSwitch::classicPreferred()
{
    return uiModeValue() == QLatin1String("classic");
}

void UiSwitch::setClassicPreferred(bool classic)
{
    writeUiModeValue(classic ? QStringLiteral("classic") : QStringLiteral("web"));
}

void UiSwitch::showWeb(QWidget* from)
{
    if (!g_webShell) g_webShell = new WebShellWindow();
    setClassicPreferred(false);
    g_webShell->show();
    g_webShell->raise();
    g_webShell->activateWindow();
    if (from && from != g_webShell) from->hide();
}

void UiSwitch::showClassic(QWidget* from)
{
    if (!g_classicWindow) g_classicWindow = new MainWindow();
    setClassicPreferred(true);
    g_classicWindow->show();
    g_classicWindow->raise();
    g_classicWindow->activateWindow();
    if (from && from != g_classicWindow) from->hide();
}

// ----------------------------------------------------------- WebShellWindow

WebShellWindow::WebShellWindow(QWidget* parent)
    : QMainWindow(parent)
{
    setWindowTitle("ChatApp");
    setMinimumSize(980, 640);
    resize(1280, 820);

    m_origins = ApiClient::serverOrigins();
    const QString preferred = ApiClient::serverOrigin();
    if (!preferred.isEmpty()) {
        m_origins.removeAll(preferred);
        m_origins.prepend(preferred);
    }
    if (m_origins.isEmpty())
        m_origins.append(preferred.isEmpty() ? QStringLiteral("http://localhost:8000") : preferred);
    m_originIndex = 0;
    m_baseUrl = m_origins.value(0);
    while (m_baseUrl.endsWith('/')) m_baseUrl.chop(1);
    m_webUrl = m_baseUrl + "/web/";

    setWindowIcon(makeAppIcon());
    setupUi();
    setupMenu();

    const QByteArray geo = Settings::instance().windowGeometry();
    if (!geo.isEmpty()) {
        restoreGeometry(geo);
        // Never start minimized: a window closed from the taskbar while
        // minimized used to restore in that state on the next launch.
        if (windowState() & Qt::WindowMinimized)
            setWindowState(windowState() & ~Qt::WindowMinimized);
    }

    m_view->load(QUrl(m_webUrl));
}

WebShellWindow::~WebShellWindow()
{
    delete m_devTools;
#ifdef Q_OS_WIN
    if (m_taskbar) {
        m_taskbar->SetOverlayIcon(reinterpret_cast<HWND>(winId()), nullptr, L"");
        if (m_badgeIcon) DestroyIcon(static_cast<HICON>(m_badgeIcon));
        m_badgeIcon = nullptr;
        m_taskbar->Release();
        m_taskbar = nullptr;
    }
    if (m_comInitialized) CoUninitialize();
#endif
}

void WebShellWindow::setupUi()
{
    m_stack = new QStackedWidget(this);

    m_view = new ShellView(this);
    m_view->setPage(new ShellPage(shellProfile(), QUrl(m_webUrl), m_view));
    QWebEngineSettings* ws = m_view->settings();
    ws->setAttribute(QWebEngineSettings::JavascriptEnabled, true);
    ws->setAttribute(QWebEngineSettings::LocalStorageEnabled, true);
    ws->setAttribute(QWebEngineSettings::FullScreenSupportEnabled, true);
    ws->setAttribute(QWebEngineSettings::PlaybackRequiresUserGesture, false);

    connect(m_view, &QWebEngineView::loadFinished, this, &WebShellWindow::onLoadFinished);
    connect(m_view, &QWebEngineView::titleChanged, this, [this](const QString& title) {
        const QString pageTitle = title.trimmed().isEmpty() ? QStringLiteral("ChatApp")
                                                            : title.trimmed();
        int unread = 0;
        static const QRegularExpression badgeTitle(
            QStringLiteral(R"(^\s*\((\d+)(\+?)\)\s*)"));
        const QRegularExpressionMatch match = badgeTitle.match(pageTitle);
        if (match.hasMatch()) {
            unread = match.captured(1).toInt();
            if (match.captured(2) == QStringLiteral("+")) unread = qMax(unread, 100);
        }
        updateUnreadBadge(unread);
        setWindowTitle(pageTitle.contains(QStringLiteral("ChatApp"), Qt::CaseInsensitive)
                           ? pageTitle
                           : QStringLiteral("%1 · ChatApp").arg(pageTitle));
    });
    connect(m_view->page(), &QWebEnginePage::renderProcessTerminated,
            this, &WebShellWindow::onRenderTerminated);
    connect(m_view->page(), &QWebEnginePage::fullScreenRequested, this,
            [this](QWebEngineFullScreenRequest request) {
                request.accept();
                if (request.toggleOn()) showFullScreen();
                else showNormal();
            });

    // The chat client needs microphone/camera (calls), notifications and
    // clipboard access. Grant those for our own origin only. The origin can
    // change when developer mode switches to the LAN server.
    auto sameOrigin = [](const QUrl& a, const QUrl& b) {
        return a.scheme() == b.scheme()
            && a.host() == b.host()
            && a.port(-1) == b.port(-1);
    };
    connect(m_view->page(), &QWebEnginePage::permissionRequested, this,
            [this, sameOrigin](QWebEnginePermission permission) {
                if (sameOrigin(permission.origin(), QUrl(m_webUrl)))
                    permission.grant();
                else
                    permission.deny();
            });

    // HTML5 notifications from the web client become native Windows toasts.
    QWebEngineProfile* profile = shellProfile();
    profile->setNotificationPresenter(
        [this](std::unique_ptr<QWebEngineNotification> notification) {
            presentNotification(std::move(notification));
        });

    // Persistent permissions can be granted up front so nothing pops up twice.
    const QUrl pageUrl(m_webUrl);
    for (QWebEnginePermission::PermissionType type :
         {QWebEnginePermission::PermissionType::Notifications,
          QWebEnginePermission::PermissionType::ClipboardReadWrite}) {
        QWebEnginePermission permission = profile->queryPermission(pageUrl, type);
        if (permission.isValid()) permission.grant();
    }

    // Error page (server unreachable / tunnel reconnecting).
    m_errorPage = new QWidget(this);
    auto* lay = new QVBoxLayout(m_errorPage);
    lay->setContentsMargins(48, 48, 48, 48);
    lay->addStretch(1);

    auto* title = new QLabel(QStringLiteral("Can't reach the ChatApp server"), m_errorPage);
    title->setAlignment(Qt::AlignCenter);
    title->setStyleSheet(QStringLiteral("font-size: 22px; font-weight: 700; color: #e8eef7;"));

    m_errorDetail = new QLabel(m_errorPage);
    m_errorDetail->setAlignment(Qt::AlignCenter);
    m_errorDetail->setWordWrap(true);
    m_errorDetail->setStyleSheet(QStringLiteral("color: #8fa3b8; font-size: 14px;"));

    auto* note = new QLabel(QStringLiteral("Retrying automatically every 8 seconds."), m_errorPage);
    note->setAlignment(Qt::AlignCenter);
    note->setStyleSheet(QStringLiteral("color: #5f7285; font-size: 12px;"));

    auto* retryBtn = new QPushButton(QStringLiteral("Retry now"), m_errorPage);
    auto* classicBtn = new QPushButton(QStringLiteral("Use the classic interface"), m_errorPage);
    auto* browserBtn = new QPushButton(QStringLiteral("Open in browser"), m_errorPage);

    auto* row = new QHBoxLayout();
    row->addStretch(1);
    row->addWidget(retryBtn);
    row->addWidget(classicBtn);
    row->addWidget(browserBtn);
    row->addStretch(1);

    lay->addWidget(title);
    lay->addSpacing(8);
    lay->addWidget(m_errorDetail);
    lay->addSpacing(14);
    lay->addLayout(row);
    lay->addSpacing(6);
    lay->addWidget(note);
    lay->addStretch(1);

    connect(retryBtn, &QPushButton::clicked, this, &WebShellWindow::reloadPage);
    connect(classicBtn, &QPushButton::clicked, this, [this] { UiSwitch::showClassic(this); });
    connect(browserBtn, &QPushButton::clicked, this, &WebShellWindow::openInBrowser);

    m_stack->addWidget(m_view);
    m_stack->addWidget(m_errorPage);
    setCentralWidget(m_stack);

    m_retryTimer = new QTimer(this);
    m_retryTimer->setInterval(8000);
    connect(m_retryTimer, &QTimer::timeout, this, [this] {
        // Start over with the primary server; onLoadFinished will walk the
        // fallback list again if it is still unreachable.
        loadOriginAt(0);
    });

    statusBar()->showMessage(QStringLiteral("Loading %1 …").arg(m_webUrl));
}

void WebShellWindow::setupMenu()
{
    QMenu* fileMenu = menuBar()->addMenu(QStringLiteral("&File"));

    QAction* actReload = fileMenu->addAction(QStringLiteral("&Reload"));
    actReload->setShortcut(QKeySequence(QStringLiteral("Ctrl+R")));
    connect(actReload, &QAction::triggered, this, &WebShellWindow::reloadPage);

    QAction* actBrowser = fileMenu->addAction(QStringLiteral("Open in &browser"));
    connect(actBrowser, &QAction::triggered, this, &WebShellWindow::openInBrowser);

    fileMenu->addSeparator();
    QAction* actQuit = fileMenu->addAction(QStringLiteral("&Quit"));
    actQuit->setShortcut(QKeySequence(QStringLiteral("Ctrl+Q")));
    connect(actQuit, &QAction::triggered, qApp, [] { QApplication::quit(); });

    QMenu* viewMenu = menuBar()->addMenu(QStringLiteral("&View"));

    QAction* actZoomIn = viewMenu->addAction(QStringLiteral("Zoom &In"));
    actZoomIn->setShortcuts({QKeySequence(QKeySequence::ZoomIn), QKeySequence(QStringLiteral("Ctrl+="))});
    connect(actZoomIn, &QAction::triggered, this, &WebShellWindow::zoomIn);

    QAction* actZoomOut = viewMenu->addAction(QStringLiteral("Zoom &Out"));
    actZoomOut->setShortcuts({QKeySequence(QKeySequence::ZoomOut), QKeySequence(QStringLiteral("Ctrl+-"))});
    connect(actZoomOut, &QAction::triggered, this, &WebShellWindow::zoomOut);

    QAction* actZoomReset = viewMenu->addAction(QStringLiteral("&Reset zoom"));
    actZoomReset->setShortcut(QKeySequence(QStringLiteral("Ctrl+0")));
    connect(actZoomReset, &QAction::triggered, this, &WebShellWindow::zoomReset);

    viewMenu->addSeparator();
    m_fullScreenAction = viewMenu->addAction(QStringLiteral("&Fullscreen"));
    m_fullScreenAction->setCheckable(true);
    m_fullScreenAction->setShortcut(QKeySequence(QStringLiteral("F11")));
    connect(m_fullScreenAction, &QAction::toggled, this, &WebShellWindow::toggleFullScreen);

    viewMenu->addSeparator();
    m_devToolsAction = viewMenu->addAction(QStringLiteral("Developer &tools"));
    m_devToolsAction->setShortcut(QKeySequence(QStringLiteral("Ctrl+Shift+I")));
    m_devToolsAction->setVisible(Settings::instance().developerMode());
    connect(m_devToolsAction, &QAction::triggered, this, &WebShellWindow::openDevTools);
    connect(&Settings::instance(), &Settings::developerModeChanged,
            this, [this](bool) { updateDevToolsAction(); });

    QMenu* ifaceMenu = menuBar()->addMenu(QStringLiteral("&Interface"));
    QAction* actClassic = ifaceMenu->addAction(QStringLiteral("&Classic desktop interface"));
    actClassic->setShortcut(QKeySequence(QStringLiteral("Ctrl+Shift+C")));
    connect(actClassic, &QAction::triggered, this, [this] { UiSwitch::showClassic(this); });

    ifaceMenu->addSeparator();
    m_alwaysOnTopAction = ifaceMenu->addAction(QStringLiteral("Always on &top"));
    m_alwaysOnTopAction->setCheckable(true);
    connect(m_alwaysOnTopAction, &QAction::toggled, this, [this](bool on) {
        const bool visible = isVisible();
        setWindowFlag(Qt::WindowStaysOnTopHint, on);
        if (visible) show();
    });

    QMenu* helpMenu = menuBar()->addMenu(QStringLiteral("&Help"));
    QAction* actAbout = helpMenu->addAction(QStringLiteral("&About"));
    connect(actAbout, &QAction::triggered, this, &WebShellWindow::showAbout);

    // F5 is a hidden developer gesture: five presses in a row toggle developer
    // mode. A single press still reloads, after a short pause so the sequence
    // can be detected without reloading on every keypress.
    m_f5Action = new QAction(this);
    m_f5Action->setShortcut(QKeySequence(QStringLiteral("F5")));
    m_f5Action->setShortcutContext(Qt::WindowShortcut);
    addAction(m_f5Action);
    connect(m_f5Action, &QAction::triggered, this, &WebShellWindow::handleF5);

    m_f5Timer = new QTimer(this);
    m_f5Timer->setSingleShot(true);
    m_f5Timer->setInterval(1000);
    connect(m_f5Timer, &QTimer::timeout, this, [this] {
        if (m_f5Count == 1)
            reloadPage();
        m_f5Count = 0;
    });
}

void WebShellWindow::updateDevToolsAction()
{
    if (m_devToolsAction)
        m_devToolsAction->setVisible(Settings::instance().developerMode());
}

void WebShellWindow::handleF5()
{
    ++m_f5Count;
    if (m_f5Count >= 5) {
        if (m_f5Timer) m_f5Timer->stop();
        m_f5Count = 0;
        toggleDeveloperMode();
        return;
    }
    if (m_f5Timer) m_f5Timer->start();
}

void WebShellWindow::applyServerOrigin()
{
    m_origins = ApiClient::serverOrigins();
    const QString preferred = ApiClient::serverOrigin();
    if (!preferred.isEmpty()) {
        m_origins.removeAll(preferred);
        m_origins.prepend(preferred);
    }
    if (m_origins.isEmpty())
        m_origins.append(preferred.isEmpty() ? QStringLiteral("http://localhost:8000") : preferred);

    m_originIndex = 0;
    loadOriginAt(0);
}

void WebShellWindow::loadOriginAt(int index)
{
    if (m_origins.isEmpty())
        return;
    if (index < 0)
        index = 0;
    if (index >= m_origins.size())
        index = m_origins.size() - 1;

    m_originIndex = index;
    m_baseUrl = m_origins.value(index);
    while (m_baseUrl.endsWith('/')) m_baseUrl.chop(1);
    m_webUrl = m_baseUrl + "/web/";

    // The shell page enforces same-origin navigation. Point it at the new
    // origin before loading, otherwise the fallback URL would open externally.
    if (auto* shellPage = dynamic_cast<ShellPage*>(m_view->page()))
        shellPage->setAppOrigin(QUrl(m_webUrl));

    // Re-grant persistent permissions for the new origin (tunnel vs LAN).
    const QUrl pageUrl(m_webUrl);
    for (QWebEnginePermission::PermissionType type :
         {QWebEnginePermission::PermissionType::Notifications,
          QWebEnginePermission::PermissionType::ClipboardReadWrite}) {
        QWebEnginePermission permission = shellProfile()->queryPermission(pageUrl, type);
        if (permission.isValid()) permission.grant();
    }

    m_retryTimer->stop();
    statusBar()->showMessage(QStringLiteral("Loading %1 …").arg(m_webUrl));
    m_view->load(QUrl(m_webUrl));
}

bool WebShellWindow::tryNextOrigin()
{
    if (m_originIndex + 1 >= m_origins.size())
        return false;
    loadOriginAt(m_originIndex + 1);
    return true;
}

void WebShellWindow::toggleDeveloperMode()
{
    Settings& settings = Settings::instance();
    const bool enable = !settings.developerMode();
    settings.setDeveloperMode(enable);
    settings.sync();
    updateDevToolsAction();
    applyServerOrigin();

    if (!enable) {
        statusBar()->showMessage(QStringLiteral("Developer mode off — normal server"), 6000);
        return;
    }

    // Never embed or display credentials here. Test accounts (if any) are
    // configured and entered by the developer through the normal login UI.
    const QString lan = ApiClient::lanOrigin();
    const QString origin = ApiClient::serverOrigin();

    QString detail = QStringLiteral(
        "<b>Developer mode enabled</b><br><br>"
        "Server: <code>%1</code><br><br>"
        "Press <b>F5</b> five times again to return to the normal server.")
        .arg(origin.toHtmlEscaped());

    if (lan.isEmpty()) {
        detail += QStringLiteral(
            "<br><br><b>No LAN address was found.</b> Create "
            "<code>server.lan.txt</code> next to the app with the LAN server URL.");
    }

    QMessageBox::information(this, QStringLiteral("Developer mode"), detail);
}

void WebShellWindow::updateUnreadBadge(int count)
{
    count = qBound(0, count, 100);
    if (count == m_unreadBadge) return;
    m_unreadBadge = count;
    const QIcon icon = count > 0 ? makeBadgedIcon(count) : makeAppIcon();
    setWindowIcon(icon);
    if (m_tray) {
        m_tray->setIcon(icon);
        m_tray->setToolTip(count > 0
            ? QStringLiteral("ChatApp - %1 unread message%2")
                  .arg(count > 99 ? QStringLiteral("99+") : QString::number(count))
                  .arg(count == 1 ? QString() : QStringLiteral("s"))
            : QStringLiteral("ChatApp"));
    }
#ifdef Q_OS_WIN
    setTaskbarOverlay(count);
#endif
}

#ifdef Q_OS_WIN
void WebShellWindow::setTaskbarOverlay(int count)
{
    if (!m_comInitialized) {
        const HRESULT result = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
        if (SUCCEEDED(result)) m_comInitialized = true;
    }
    if (!m_taskbar) {
        const HRESULT result = CoCreateInstance(
            CLSID_TaskbarList, nullptr, CLSCTX_INPROC_SERVER, IID_ITaskbarList3,
            reinterpret_cast<void**>(&m_taskbar));
        if (FAILED(result) || !m_taskbar) {
            m_taskbar = nullptr;
            return;
        }
        if (FAILED(m_taskbar->HrInit())) {
            m_taskbar->Release();
            m_taskbar = nullptr;
            return;
        }
    }
    if (m_badgeIcon) {
        DestroyIcon(static_cast<HICON>(m_badgeIcon));
        m_badgeIcon = nullptr;
    }
    HICON overlay = nullptr;
    if (count > 0) overlay = hiconFromPixmap(makeBadgeOverlay(count));
    m_taskbar->SetOverlayIcon(
        reinterpret_cast<HWND>(winId()), overlay,
        count > 0 ? L"Unread messages" : L"");
    m_badgeIcon = overlay;
}
#endif

void WebShellWindow::presentNotification(std::unique_ptr<QWebEngineNotification> notification)
{
    if (!notification) return;

    if (!Settings::instance().enableNotifications() || !QSystemTrayIcon::isSystemTrayAvailable()) {
        notification->close();
        return;
    }

    if (!m_tray) {
        m_tray = new QSystemTrayIcon(
            m_unreadBadge > 0 ? makeBadgedIcon(m_unreadBadge) : windowIcon(), this);
        m_tray->setToolTip(QStringLiteral("ChatApp"));
        connect(m_tray, &QSystemTrayIcon::activated, this,
                [this](QSystemTrayIcon::ActivationReason reason) {
                    if (reason == QSystemTrayIcon::Trigger) {
                        showNormal();
                        raise();
                        activateWindow();
                    }
                });
        connect(m_tray, &QSystemTrayIcon::messageClicked, this, [this] {
            showNormal();
            raise();
            activateWindow();
            if (m_activeNotification) {
                m_activeNotification->click();
                m_activeNotification->deleteLater();
                m_activeNotification = nullptr;
            }
        });
        m_tray->show();
    }

    if (m_activeNotification) {
        m_activeNotification->deleteLater();
        m_activeNotification = nullptr;
    }

    QWebEngineNotification* raw = notification.release();
    m_activeNotification = raw;
    m_tray->showMessage(raw->title(), raw->message(), QSystemTrayIcon::Information, 6000);
    raw->show();
    connect(raw, &QWebEngineNotification::closed, this, [this, raw] {
        if (m_activeNotification == raw) m_activeNotification = nullptr;
        raw->deleteLater();
    });
}

void WebShellWindow::showWebPage()
{
    m_retryTimer->stop();
    m_stack->setCurrentWidget(m_view);
    if (Settings::instance().developerMode())
        statusBar()->showMessage(QStringLiteral("Developer mode · %1").arg(m_baseUrl));
    else
        statusBar()->showMessage(QStringLiteral("Connected · %1").arg(m_baseUrl), 4000);
}

void WebShellWindow::showErrorPage(const QString& detail)
{
    m_errorDetail->setText(detail);
    m_stack->setCurrentWidget(m_errorPage);
    statusBar()->showMessage(QStringLiteral("Offline — retrying…"));
    if (!m_retryTimer->isActive()) m_retryTimer->start();
}

void WebShellWindow::reloadPage()
{
    m_retryTimer->stop();
    // A manual reload starts at the primary server again; if it is down,
    // onLoadFinished falls through to the other entries in server.txt.
    loadOriginAt(0);
}

void WebShellWindow::onLoadFinished(bool ok)
{
    if (ok) {
        ApiClient::setPreferredOrigin(m_baseUrl);
        showWebPage();
        return;
    }

    // server.txt may list more than one tunnel. Try the next one before
    // showing the offline page, so a dead primary tunnel fails over silently.
    if (tryNextOrigin()) {
        statusBar()->showMessage(QStringLiteral("Primary server unavailable — trying %1 …")
                                     .arg(m_webUrl));
        return;
    }

    showErrorPage(QStringLiteral("Could not load any ChatApp server.\n\n"
                                 "Tried:\n%1\n\n"
                                 "Check that the server and its tunnel are running. "
                                 "Press F5 five times to switch between the normal "
                                 "and developer (LAN) server.")
                      .arg(m_origins.join(QStringLiteral("\n"))));
}

void WebShellWindow::onRenderTerminated()
{
    showErrorPage(QStringLiteral("The embedded browser stopped unexpectedly. "
                                 "Reloading will start it again."));
}

void WebShellWindow::openInBrowser()
{
    QDesktopServices::openUrl(QUrl(m_webUrl));
}

void WebShellWindow::zoomIn()
{
    m_zoom = qMin(3.0, m_zoom + 0.1);
    m_view->setZoomFactor(m_zoom);
}

void WebShellWindow::zoomOut()
{
    m_zoom = qMax(0.4, m_zoom - 0.1);
    m_view->setZoomFactor(m_zoom);
}

void WebShellWindow::zoomReset()
{
    m_zoom = 1.0;
    m_view->setZoomFactor(1.0);
}

void WebShellWindow::toggleFullScreen(bool on)
{
    if (on) showFullScreen();
    else showNormal();
}

void WebShellWindow::openDevTools()
{
    if (!m_devTools) {
        m_devTools = new QWebEngineView();
        m_devTools->setWindowTitle(QStringLiteral("ChatApp — developer tools"));
        m_devTools->resize(1000, 700);
        m_devTools->settings()->setAttribute(QWebEngineSettings::JavascriptEnabled, true);
        m_view->page()->setDevToolsPage(m_devTools->page());
    }
    m_devTools->show();
    m_devTools->raise();
    m_devTools->activateWindow();
}

void WebShellWindow::showAbout()
{
    QMessageBox::about(
        this, QStringLiteral("About ChatApp"),
        QStringLiteral("<b>ChatApp desktop</b> — web interface<br>"
                       "Version %1<br><br>"
                       "Server: <a href=\"%2\">%2</a><br>"
                       "Web UI: <a href=\"%3\">%3</a><br><br>"
                       "The classic Qt interface is still included:<br>"
                       "<b>Interface → Classic desktop interface</b> (Ctrl+Shift+C).")
            .arg(QApplication::applicationVersion(),
                 m_baseUrl.toHtmlEscaped(),
                 m_webUrl.toHtmlEscaped()));
}

void WebShellWindow::closeEvent(QCloseEvent* event)
{
    if (!isMinimized())
        Settings::instance().setWindowGeometry(saveGeometry());
    Settings::instance().sync();
    QMainWindow::closeEvent(event);
}
