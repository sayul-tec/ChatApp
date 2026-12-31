#include "MainWindow.h"
#include "ServerListWidget.h"
#include "ChannelListWidget.h"
#include "ChatViewWidget.h"
#include "MembersPanelWidget.h"
#include "LoginWidget.h"
#include "RegisterWidget.h"
#include "AccountDialog.h"
#include "SudoDialog.h"
#include "MembersDialog.h"
#include "FriendsDialog.h"
#include "NotificationCenterDialog.h"
#include "SearchDialog.h"
#include "ServerSettingsDialog.h"
#include "InvitesDialog.h"
#include "WebShellWindow.h"
#include "../utils/Settings.h"

#include <QSplitter>
#include <QCloseEvent>
#include <QMessageBox>
#include <QTimer>
#include <QStatusBar>
#include <QInputDialog>
#include <QJsonArray>
#include <QDebug>
#include <QHBoxLayout>
#include <QLineEdit>
#include <QApplication>
#include <QClipboard>
#include <QLabel>
#include <QPushButton>
#include <QSystemTrayIcon>
#include <QHostInfo>
#include <QSysInfo>
#include <QFileDialog>
#include <QFileInfo>
#include <QFile>
#include <QMimeDatabase>
#include <QIcon>
#include <QPainter>
#include <QMenu>
#include <QMenuBar>
#include <QKeySequence>
#include <QAction>

MainWindow::MainWindow(QWidget *parent)
    : QMainWindow(parent)
{
    setWindowTitle("ChatApp - net_fix.co");
    setMinimumSize(900, 600);
    resize(1280, 800);

    Settings& s = Settings::instance();
    if (!s.windowGeometry().isEmpty()) {
        restoreGeometry(s.windowGeometry());
        if (windowState() & Qt::WindowMinimized)
            setWindowState(windowState() & ~Qt::WindowMinimized);
    }
    if (!s.windowState().isEmpty()) restoreState(s.windowState());

    m_api = new ApiClient(this);
    m_api->setBaseUrl(ApiClient::apiBaseUrl());
    // Label new "'remember me'" devices so they're recognizable in Account
    // Settings ("forget the laptop but keep the phone").
    {
        QString deviceName = QHostInfo::localHostName();
        if (deviceName.isEmpty()) deviceName = "This PC";
        const QString os = QSysInfo::prettyProductName();
        if (!os.isEmpty()) deviceName += " (" + os + ")";
        m_api->setDeviceName(deviceName.left(64));
    }

    setupUI();
    connectSignals();

    showLogin();
}

void MainWindow::setupUI()
{
    // Interface menu: flip back to the web-shell UI (the default look).
    {
        QMenu* iface = menuBar()->addMenu(QStringLiteral("&Interface"));
        QAction* actWeb = iface->addAction(QStringLiteral("&Web interface"));
        actWeb->setShortcut(QKeySequence(QStringLiteral("Ctrl+Shift+W")));
        connect(actWeb, &QAction::triggered, this, [this] { UiSwitch::showWeb(this); });
    }

    m_authStack = new QStackedWidget(this);
    setCentralWidget(m_authStack);

    m_loginWidget = new LoginWidget();
    m_authStack->addWidget(m_loginWidget);

    m_registerWidget = new RegisterWidget();
    m_authStack->addWidget(m_registerWidget);

    m_chatPage = new QWidget();
    m_chatPage->setObjectName("chatPage");
    QHBoxLayout* chatRoot = new QHBoxLayout(m_chatPage);
    chatRoot->setContentsMargins(0, 0, 0, 0);
    chatRoot->setSpacing(0);

    m_serverList = new ServerListWidget();
    m_channelList = new ChannelListWidget();
    m_chatView = new ChatViewWidget();
    m_membersPanel = new MembersPanelWidget();

    chatRoot->addWidget(m_serverList);
    chatRoot->addWidget(m_channelList);
    chatRoot->addWidget(m_chatView, 1);
    chatRoot->addWidget(m_membersPanel);

    m_authStack->addWidget(m_chatPage);

    statusBar()->setObjectName("statusBar");
    statusBar()->showMessage("Disconnected");
}

void MainWindow::connectSignals()
{
    // Auth
    connect(m_loginWidget, &LoginWidget::loginRequested, this, &MainWindow::onLoginRequested);
    connect(m_loginWidget, &LoginWidget::registerRequested, this, [this]() {
        m_authStack->setCurrentWidget(m_registerWidget);
    });
    connect(m_registerWidget, &RegisterWidget::registerRequested, this, &MainWindow::onRegisterRequested);
    connect(m_registerWidget, &RegisterWidget::backToLogin, this, [this]() {
        m_authStack->setCurrentWidget(m_loginWidget);
    });

    // A failed request may move the API to the fallback server listed in
    // server.txt. Keep the live WebSocket on the same server, using a fresh
    // ticket from that server (the ticket is never put in the URL).
    connect(m_api, &ApiClient::originChanged, this, [this](const QString&) {
        if (!m_ws || m_accessToken.isEmpty())
            return;
        m_ws->disconnect();
        connectWebSocket(true);
        statusBar()->showMessage(QStringLiteral("Switched server; reconnecting…"), 5000);
    });

    // Two-factor authentication
    connect(m_loginWidget, &LoginWidget::twoFactorRequested, this, &MainWindow::onTwoFactorRequested);
    connect(m_loginWidget, &LoginWidget::twoFactorResendRequested, this, &MainWindow::onTwoFactorResendRequested);
    connect(m_loginWidget, &LoginWidget::twoFactorCancelled, this, &MainWindow::onTwoFactorCancelled);

    // Server list
    connect(m_serverList, &ServerListWidget::serverSelected, this, &MainWindow::onServerSelected);
    connect(m_serverList, &ServerListWidget::addServerClicked, this, &MainWindow::onAddServerClicked);

    // Channel list
    connect(m_channelList, &ChannelListWidget::channelSelected, this, &MainWindow::onChannelSelected);
    connect(m_channelList, &ChannelListWidget::dmSelected, this, &MainWindow::onDmSelected);
    connect(m_channelList, &ChannelListWidget::createChannelClicked, this, &MainWindow::onCreateChannelClicked);
    connect(m_channelList, &ChannelListWidget::createDMClicked, this, &MainWindow::onCreateDMClicked);
    connect(m_channelList, &ChannelListWidget::settingsClicked, this, &MainWindow::onSettingsClicked);
    connect(m_channelList, &ChannelListWidget::logoutClicked, this, &MainWindow::onLogout);
    connect(m_channelList, &ChannelListWidget::membersClicked, this, &MainWindow::onMembersClicked);
    connect(m_channelList, &ChannelListWidget::inviteClicked, this, &MainWindow::onInviteClicked);
    connect(m_channelList, &ChannelListWidget::chatActionRequested, this, &MainWindow::onChatActionRequested);
    connect(m_channelList, &ChannelListWidget::friendsClicked, this, &MainWindow::onFriendsClicked);
    connect(m_channelList, &ChannelListWidget::searchClicked, this, &MainWindow::onSearchClicked);
    connect(m_channelList, &ChannelListWidget::notificationsClicked, this, &MainWindow::onNotificationsClicked);
    connect(m_channelList, &ChannelListWidget::serverSettingsClicked, this, &MainWindow::onServerSettingsClicked);

    // Chat view
    connect(m_chatView, &ChatViewWidget::sendMessageRequested, this, &MainWindow::onSendMessage);
    connect(m_chatView, &ChatViewWidget::attachRequested, this, &MainWindow::onAttachRequested);
    connect(m_chatView, &ChatViewWidget::editMessageRequested, this, &MainWindow::onEditMessage);
    connect(m_chatView, &ChatViewWidget::deleteMessageRequested, this, &MainWindow::onDeleteMessage);
    connect(m_chatView, &ChatViewWidget::reactionRequested, this, &MainWindow::onReaction);
    connect(m_chatView, &ChatViewWidget::removeReactionRequested, this, &MainWindow::onRemoveReaction);
    connect(m_chatView, &ChatViewWidget::typingStarted, this, &MainWindow::onTypingStarted);
    connect(m_chatView, &ChatViewWidget::typingStopped, this, &MainWindow::onTypingStopped);
    connect(m_chatView, &ChatViewWidget::notificationsRequested, this, &MainWindow::onNotificationsClicked);
    connect(m_chatView, &ChatViewWidget::membersRequested, this, &MainWindow::onMembersClicked);
    connect(m_chatView, &ChatViewWidget::inviteRequested, this, &MainWindow::onInviteClicked);
    connect(m_chatView, &ChatViewWidget::searchRequested, this, [this](const QString& query) {
        openSearch(query);
    });

    // Members panel
    connect(m_membersPanel, &MembersPanelWidget::messageUserRequested, this, &MainWindow::openDmWithUser);

    // Heartbeat
    m_heartbeatTimer = new QTimer(this);
    m_heartbeatTimer->setInterval(30000);
    connect(m_heartbeatTimer, &QTimer::timeout, this, &MainWindow::onHeartbeat);

    // Typing stop timer
    m_typingTimer = new QTimer(this);
    m_typingTimer->setSingleShot(true);
    m_typingTimer->setInterval(3000);
    connect(m_typingTimer, &QTimer::timeout, this, &MainWindow::onTypingStopped);
}

void MainWindow::connectSignalsWS()
{
    connect(m_ws, &WebSocketClient::connected, this, &MainWindow::onWsConnected);
    connect(m_ws, &WebSocketClient::disconnected, this, &MainWindow::onWsDisconnected);
    connect(m_ws, &WebSocketClient::errorOccurred, this, &MainWindow::onWsError);
    connect(m_ws, &WebSocketClient::reconnectRequested, this, [this]() {
        connectWebSocket(false);
    });

    connect(m_ws, QOverload<const Protocol::BaseMessage&>::of(&WebSocketClient::messageReceived),
            this, &MainWindow::onRawMessage);

    connect(m_ws, &WebSocketClient::serverListReceived, this, &MainWindow::onServerList);
    connect(m_ws, &WebSocketClient::channelListReceived, this, &MainWindow::onChannelList);

    connect(m_ws, QOverload<const Protocol::MessageInfo&>::of(&WebSocketClient::messageReceived),
            this, &MainWindow::onMessageInfo);
    connect(m_ws, &WebSocketClient::messageUpdated, this, &MainWindow::onMessageUpdatedInfo);
    connect(m_ws, &WebSocketClient::messageDeleted, this, &MainWindow::onMessageDeleted);
    connect(m_ws, &WebSocketClient::channelCreated, this, &MainWindow::onChannelCreated);
    connect(m_ws, &WebSocketClient::channelDeleted, this, &MainWindow::onChannelDeleted);
    connect(m_ws, &WebSocketClient::typingStarted, this, &MainWindow::onTypingEvent);
    connect(m_ws, &WebSocketClient::typingStopped, this, &MainWindow::onTypingStopEvent);
    connect(m_ws, &WebSocketClient::userPresenceUpdated, this, &MainWindow::onPresenceUpdate);
    connect(m_ws, &WebSocketClient::reactionAdded, this, &MainWindow::onReactionAdded);
    connect(m_ws, &WebSocketClient::reactionRemoved, this, &MainWindow::onReactionRemoved);
    connect(m_ws, &WebSocketClient::serverMemberLeft, this, &MainWindow::onServerMemberLeft);
    connect(m_ws, &WebSocketClient::notificationReceived, this, &MainWindow::onNotification);
    connect(m_ws, &WebSocketClient::dmReadReceived, this, &MainWindow::onDmReadReceived);
}

void MainWindow::showLogin()
{
    m_authStack->setCurrentWidget(m_loginWidget);
}

void MainWindow::onLoginRequested(const QString& username, const QString& password)
{
    m_loginWidget->setLoading(true);
    m_api->setAccessToken("");
    m_rememberMe = false;

    // A remembered device skips the 2FA step on this machine.
    const QString trusted = Settings::instance().trustedToken(username);
    qDebug() << "[auth] login attempt for" << username << "- remembered device token:" << (!trusted.isEmpty());
    m_api->login(username, password, trusted, [this, username, password](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            // A deactivated account can be brought back from the login screen.
            if (error.contains("deactivated", Qt::CaseInsensitive)) {
                promptReactivate(username, password);
            } else {
                m_loginWidget->showError(error);
            }
            return;
        }
        // The account has 2FA enabled: ask for a code first
        if (resp["requires_2fa"].toBool()) {
            // We sent a remembered-device token and the server still wants a
            // code: the token is dead (expired or revoked). Drop it so the
            // next login starts clean instead of silently failing forever.
            if (!Settings::instance().trustedToken(username).isEmpty()) {
                qDebug() << "[auth] remembered device was rejected by the server - clearing stale token";
                Settings::instance().setTrustedToken(username, "");
            }
            m_temp2faToken = resp["temp_token"].toString();
            m_2faMethod = resp["method"].toString("totp");
            m_rememberMe = m_loginWidget->rememberMe();
            m_loginWidget->setLoading(false);
            if (m_2faMethod == "email") {
                const QString masked = resp["masked_email"].toString();
                const QString hint = resp["hint"].toString().isEmpty()
                    ? QString("We emailed a 6-digit code to %1. Enter it below.").arg(masked)
                    : resp["hint"].toString();
                const bool developerCode = resp["code_never_expires"].toBool();
                m_loginWidget->showEmailStep(
                    hint, developerCode ? resp["dev_code"].toString() : QString());
                statusBar()->showMessage(developerCode
                    ? "Developer code — never expires"
                    : resp["delivery_failed"].toBool()
                        ? "The email could not be sent"
                        : "Check your email for the login code");
            } else {
                m_loginWidget->show2faStep();
                statusBar()->showMessage("Two-factor authentication required");
            }
            return;
        }
        m_accessToken = resp["access_token"].toString();
        m_refreshToken = resp["refresh_token"].toString();
        QJsonObject user = resp["user"].toObject();
        m_currentUserId = user["id"].toString();
        m_currentUsername = user["username"].toString();
        updateSudoFromResponse(resp);
        onAuthSuccess();
    });
}

void MainWindow::onTwoFactorRequested(const QString& code)
{
    if (m_temp2faToken.isEmpty()) {
        m_loginWidget->showError("Session expired — sign in again");
        m_loginWidget->resetToLogin();
        return;
    }

    m_loginWidget->setLoading(true);
    if (m_2faMethod == "email") {
        m_api->loginEmailVerify(m_temp2faToken, code, m_rememberMe, [this](const QJsonObject& resp, const QString& error) {
            finishTwoFactor(resp, error);
        });
    } else {
        m_api->loginTwoFactor(m_temp2faToken, code, m_rememberMe, [this](const QJsonObject& resp, const QString& error) {
            finishTwoFactor(resp, error);
        });
    }
}

void MainWindow::onTwoFactorResendRequested()
{
    if (m_temp2faToken.isEmpty() || m_2faMethod != "email") return;

    m_api->loginEmailResend(m_temp2faToken, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            // Keep whatever the user was typing; the error is just about resending.
            m_loginWidget->showError(error, false);
            return;
        }
        const QString masked = resp["masked_email"].toString();
        const QString hint = resp["hint"].toString().isEmpty()
            ? QString("We emailed a new code to %1. Enter it below.").arg(masked)
            : resp["hint"].toString();
        const bool developerCode = resp["code_never_expires"].toBool();
        m_loginWidget->updateEmailStep(
            hint, developerCode ? resp["dev_code"].toString() : QString());
        statusBar()->showMessage(developerCode
            ? "The developer code never expires"
            : resp["delivery_failed"].toBool()
                ? "The email could not be sent"
                : "A new code was sent");
    });
}

void MainWindow::finishTwoFactor(const QJsonObject& resp, const QString& error)
{
    if (!error.isEmpty()) {
        m_loginWidget->showError(error);
        return;
    }
    m_temp2faToken.clear();
    m_accessToken = resp["access_token"].toString();
    m_refreshToken = resp["refresh_token"].toString();
    QJsonObject user = resp["user"].toObject();
    m_currentUserId = user["id"].toString();
    m_currentUsername = user["username"].toString();

    // "Remember me" was ticked: keep this device's token for next time.
    const QString trusted = resp["trusted_token"].toString();
    if (!trusted.isEmpty()) {
        qDebug() << "[auth] device remembered - token stored for" << m_currentUsername;
        Settings::instance().setTrustedToken(m_currentUsername, trusted);
    }
    updateSudoFromResponse(resp);
    onAuthSuccess();
}

void MainWindow::onTwoFactorCancelled()
{
    m_temp2faToken.clear();
    m_2faMethod = "totp";
    m_loginWidget->resetToLogin();
}

void MainWindow::onRegisterRequested(const QString& username, const QString& email, const QString& password)
{
    m_registerWidget->setLoading(true);

    m_api->registerUser(username, email, password, [this, username, password](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            m_registerWidget->showError(error);
            return;
        }
        // Auto-login after registration
        m_authStack->setCurrentWidget(m_loginWidget);
        m_loginWidget->setLoading(true);
        m_api->login(username, password, QString(), [this](const QJsonObject& loginResp, const QString& loginError) {
            if (!loginError.isEmpty()) {
                m_loginWidget->showError(loginError);
                return;
            }
            m_accessToken = loginResp["access_token"].toString();
            m_refreshToken = loginResp["refresh_token"].toString();
            QJsonObject user = loginResp["user"].toObject();
            m_currentUserId = user["id"].toString();
            m_currentUsername = user["username"].toString();
            onAuthSuccess();
        });
    });
}

void MainWindow::onAuthSuccess()
{
    m_loginWidget->setLoading(false);
    m_registerWidget->setLoading(false);
    m_api->setAccessToken(m_accessToken);
    m_promptedCreateServer = false;

    // Connect WebSocket: fetch a fresh short-lived ticket, then pass it in the
    // chatapp.v1.<ticket> subprotocol (never as a URL token/query parameter).
    if (m_ws) {
        m_ws->disconnect();
        m_ws->deleteLater();
    }
    m_ws = new WebSocketClient(this);
    connectSignalsWS();
    connectWebSocket(true);

    m_heartbeatTimer->start();
    m_authStack->setCurrentWidget(m_chatPage);
    statusBar()->showMessage("Connected as " + m_currentUsername);

    m_channelList->setUser(m_currentUsername);
    m_chatView->setCurrentUsername(m_currentUsername);
    m_loginWidget->resetToLogin();
    m_presence.clear();
    m_dmReadAt.clear();
    m_membersPanel->clearAll();
    m_membersPanel->setCurrentUserId(m_currentUserId);
    refreshServers();
    refreshDMs();
    refreshLocks();
    refreshNotificationBadge();
    loadFriendsPanel();
}

void MainWindow::connectWebSocket(bool resetBackoff)
{
    if (!m_ws || m_accessToken.isEmpty()) return;
    const int seq = ++m_wsConnectSeq;
    m_api->setAccessToken(m_accessToken);
    m_api->createWsTicket([this, seq, resetBackoff](const QJsonObject& resp, const QString& error) {
        // Logout, origin switch or a newer connection attempt invalidates this.
        if (seq != m_wsConnectSeq || !m_ws || m_accessToken.isEmpty()) return;
        const QString ticket = resp["ticket"].toString();
        if (!error.isEmpty() || ticket.isEmpty()) {
            statusBar()->showMessage(QStringLiteral("Connecting to chat server..."));
            m_ws->scheduleReconnect();
            return;
        }
        m_ws->connectToServer(ApiClient::websocketUrl(), ticket, resetBackoff);
    });
}

// --- WebSocket handlers ---

void MainWindow::onWsConnected()
{
    statusBar()->showMessage("WebSocket connected");
    refreshServers();
}

void MainWindow::onWsDisconnected(const QString& reason)
{
    statusBar()->showMessage("Disconnected: " + reason);
}

void MainWindow::onWsError(const QString& error)
{
    statusBar()->showMessage("Error: " + error);
}

void MainWindow::onRawMessage(const Protocol::BaseMessage& msg)
{
    qDebug() << "WS raw message type:" << static_cast<int>(msg.type);
}

void MainWindow::onServerList(const QList<Protocol::ServerInfo>& servers)
{
    m_servers.clear();
    for (const auto& ps : servers) {
        Server s;
        s.id = ps.id;
        s.name = ps.name;
        s.description = ps.description;
        s.iconUrl = ps.iconUrl;
        s.ownerId = ps.ownerId;
        s.isMember = ps.isMember;
        s.memberCount = ps.memberCount;
        s.createdAt = ps.createdAt;
        m_servers.append(s);
    }
    m_serverList->setServers(m_servers);
}

void MainWindow::onChannelList(const QString& serverId, const QList<Protocol::ChannelInfo>& channels)
{
    QVector<Channel> chs;
    for (const auto& pc : channels) {
        Channel c;
        c.id = pc.id;
        c.serverId = pc.serverId;
        c.name = pc.name;
        c.topic = pc.topic;
        c.type = static_cast<ChannelType>(pc.type);
        c.position = pc.position;
        c.isJoined = pc.isJoined;
        c.unreadCount = pc.unreadCount;
        c.createdAt = pc.createdAt;
        chs.append(c);
    }
    m_channelsByServer[serverId] = chs;
    if (serverId == m_currentServerId) {
        m_channelList->setChannels(chs);
    }
}

void MainWindow::onMessageInfo(const Protocol::MessageInfo& info)
{
    Message m;
    m.id = info.id;
    m.channelId = info.channelId;
    m.dmId = info.dmId;
    m.authorId = info.authorId;
    m.author.username = info.authorName;
    m.author.avatarUrl = info.authorAvatar;
    m.content = info.content;
    m.createdAt = info.createdAt;
    m.replyToId = info.replyToId;
    m.replyToAuthor = info.replyToAuthor;
    m.replyToContent = info.replyToContent;
    m.isOwn = (info.authorId == m_currentUserId);
    m.editedAt = info.editedAt;
    m.mentions = info.mentions;

    for (const QJsonValue& a : info.attachmentData) {
        m.attachments.append(Attachment::fromJson(a.toObject()));
    }

    for (const auto& r : info.reactions) {
        Reaction react;
        react.emoji = r.emoji;
        react.count = r.count;
        react.me = r.me;
        react.userIds = r.userIds;
        m.reactions.append(react);
    }

    // Only show if it's for the current channel/DM
    bool isCurrent = (m.channelId == m_currentChannelId && !m.channelId.isEmpty())
                  || (!m.dmId.isEmpty() && m.dmId == m_currentDmId);
    if (isCurrent) {
        m_chatView->addMessage(m);
    }
    if (!m.channelId.isEmpty()) {
        m_messagesByChannel[m.channelId].append(m);
    }

    // DM extras: tell the sender we've seen it, or ping when we're elsewhere.
    if (!m.dmId.isEmpty() && !m.isOwn) {
        if (isCurrent) {
            m_api->setAccessToken(m_accessToken);
            m_api->markDmRead(m.dmId, m.id, [](const QJsonObject&, const QString&) {});
        } else {
            notifyDesktop("New message from " + m.author.username,
                          m.content.isEmpty() ? QStringLiteral("📎 Attachment") : m.content.left(80),
                          true);
        }
    }
}

void MainWindow::onMessageUpdatedInfo(const Protocol::MessageInfo& info)
{
    Message m;
    m.id = info.id;
    m.channelId = info.channelId;
    m.authorId = info.authorId;
    m.author.username = info.authorName;
    m.content = info.content;
    m.createdAt = info.createdAt;
    m.editedAt = info.editedAt;
    m.isOwn = (info.authorId == m_currentUserId);
    m_chatView->updateMessage(m);
}

void MainWindow::onMessageDeleted(const QString& messageId, const QString& channelId)
{
    Q_UNUSED(channelId);
    m_chatView->removeMessage(messageId);
}

void MainWindow::onReactionAdded(const QString& messageId, const Protocol::ReactionInfo& reaction)
{
    Reaction r;
    r.emoji = reaction.emoji;
    r.count = reaction.count;
    r.userIds = reaction.userIds;
    r.me = reaction.userIds.contains(m_currentUserId);
    m_chatView->setReactionState(messageId, r);
}

void MainWindow::onReactionRemoved(const QString& messageId, const QString& emoji, const QString& userId,
                                   const Protocol::ReactionInfo& reaction)
{
    Q_UNUSED(userId);
    Reaction r;
    r.emoji = reaction.emoji.isEmpty() ? emoji : reaction.emoji;
    r.count = reaction.count;  // 0 removes the chip entirely
    r.userIds = reaction.userIds;
    r.me = reaction.userIds.contains(m_currentUserId);
    m_chatView->setReactionState(messageId, r);
}

void MainWindow::onChannelCreated(const Protocol::ChannelInfo& info)
{
    Channel c;
    c.id = info.id;
    c.serverId = info.serverId;
    c.name = info.name;
    c.topic = info.topic;
    c.type = static_cast<ChannelType>(info.type);
    c.position = info.position;
    m_channelsByServer[info.serverId].append(c);

    if (info.serverId == m_currentServerId) {
        m_channelList->setChannels(m_channelsByServer[m_currentServerId]);
    }
}

void MainWindow::onChannelDeleted(const QString& channelId)
{
    for (auto it = m_channelsByServer.begin(); it != m_channelsByServer.end(); ++it) {
        for (int i = 0; i < it->size(); ++i) {
            if ((*it)[i].id == channelId) {
                it->removeAt(i);
                if (it.key() == m_currentServerId) {
                    m_channelList->setChannels(*it);
                }
                return;
            }
        }
    }
}

void MainWindow::onTypingEvent(const QString& channelId, const QString& userId, const QString& username)
{
    if (userId == m_currentUserId) return;
    if (channelId == m_currentChannelId || channelId == m_currentDmId) {
        QStringList users = m_typingUsers[channelId];
        if (!users.contains(username)) users.append(username);
        m_typingUsers[channelId] = users;
        m_chatView->setTypingUsers(users);
    }
}

void MainWindow::onTypingStopEvent(const QString& channelId, const QString& userId)
{
    QStringList users = m_typingUsers[channelId];
    // Remove the user - we don't have username mapping here, so clear when empty
    // Simple: clear all typing indicators for this channel after timeout
    users.clear();
    m_typingUsers[channelId] = users;
    if (channelId == m_currentChannelId) {
        m_chatView->setTypingUsers(users);
    }
}

void MainWindow::onPresenceUpdate(const Protocol::UserInfo& user)
{
    if (user.id.isEmpty()) return;
    m_presence[user.id] = user.status.isEmpty() ? QStringLiteral("online") : user.status;
    m_membersPanel->updatePresence(user.id, m_presence.value(user.id));
    emit presenceChanged(user.id, m_presence.value(user.id));
}

void MainWindow::onServerMemberLeft(const QString& serverId, const QString& userId)
{
    if (userId != m_currentUserId) {
        // Someone else left/was removed — refresh the roster in the panel.
        if (serverId == m_currentServerId) loadServerMembers(serverId);
        return;
    }

    // We were kicked, banned, or left from another device.
    statusBar()->showMessage("You are no longer a member of that server");
    if (m_currentServerId == serverId) {
        m_currentServerId.clear();
        m_currentChannelId.clear();
        m_currentDmId.clear();
        m_chatView->clearMessages();
        m_chatView->setChannelName("No channel", "");
        m_channelList->setServerName("Server");
        m_channelList->setChannels({});
        m_membersPanel->clearServerContext();
    }
    refreshServers();
}

void MainWindow::onNotification(const QString& title, const QString& body, const QJsonObject& data)
{
    const QString kind = data["kind"].toString();

    // Unread badge on the 🔔 button.
    ++m_unreadNotifications;
    m_channelList->setNotificationCount(m_unreadNotifications);

    if (kind == "mention") {
        const QString from = data["from_username"].toString();
        const QString channelId = data["channel_id"].toString();

        QString where = channelId.isEmpty() ? "a direct message" : "a channel";
        if (!channelId.isEmpty()) {
            bool found = false;
            for (auto it = m_channelsByServer.constBegin();
                 it != m_channelsByServer.constEnd() && !found; ++it) {
                for (const Channel& c : it.value()) {
                    if (c.id == channelId) {
                        where = "#" + c.name;
                        found = true;
                        break;
                    }
                }
            }
        }

        showToast(QString("💬  %1 mentioned you in %2").arg(from, where));
        QApplication::alert(this);
        statusBar()->showMessage(title.isEmpty() ? body : (title + " — " + body), 8000);
        notifyDesktop(title, body, true);
        return;
    }

    if (kind == "friend_request" || kind == "friend_accept" || kind == "mod") {
        showToast("👤  " + (title.isEmpty() ? body : title));
        notifyDesktop(title, body, true);
        statusBar()->showMessage(title, 8000);
        return;
    }

    if (!body.isEmpty()) statusBar()->showMessage(body, 8000);
    notifyDesktop(title, body, false);
}

// --- Sensitive-action confirmation (the 20-minute window) ---

bool MainWindow::sudoActive() const
{
    return m_sudoUntil.isValid() && m_sudoUntil > QDateTime::currentDateTime();
}

void MainWindow::updateSudoFromResponse(const QJsonObject& resp)
{
    if (resp.contains("sudo_until")) {
        const QString iso = resp["sudo_until"].toString();
        m_sudoUntil = iso.isEmpty() ? QDateTime() : QDateTime::fromString(iso, Qt::ISODate);
        return;
    }
    if (resp["sudo_active"].toBool()) {
        m_sudoUntil = QDateTime::currentDateTime().addSecs(20 * 60);
    }
}

void MainWindow::ensureSudo(const QString& reason, std::function<void()> action,
                            std::function<void()> onCancel)
{
    if (sudoActive()) {
        action();
        return;
    }

    QString iso;
    if (SudoDialog::confirm(m_api, this, reason, &iso)) {
        if (!iso.isEmpty()) {
            m_sudoUntil = QDateTime::fromString(iso, Qt::ISODate);
        }
        if (!m_sudoUntil.isValid()) {
            // Fallback: a fresh window lasts 20 minutes.
            m_sudoUntil = QDateTime::currentDateTime().addSecs(20 * 60);
        }
        action();
    } else if (onCancel) {
        onCancel();
    }
}

void MainWindow::showToast(const QString& text)
{
    if (!m_toast) {
        m_toast = new QLabel(this);
        m_toast->setObjectName("mentionToast");
        m_toast->setAttribute(Qt::WA_StyledBackground, true);
        m_toast->setStyleSheet(
            "QLabel#mentionToast { background: rgba(88,101,242,0.96); color: white;"
            " border-radius: 8px; padding: 8px 14px; font-size: 13px; }");
        m_toast->hide();

        m_toastTimer = new QTimer(this);
        m_toastTimer->setSingleShot(true);
        m_toastTimer->setInterval(6000);
        connect(m_toastTimer, &QTimer::timeout, m_toast, &QLabel::hide);
    }

    m_toast->setText(text);
    m_toast->adjustSize();
    m_toast->move((width() - m_toast->width()) / 2, 10);
    m_toast->raise();
    m_toast->show();
    m_toastTimer->start();
}

void MainWindow::refreshLocks()
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getChatLocks([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        QSet<QString> keys;
        const QJsonArray arr = resp["locked"].toArray();
        for (const QJsonValue& v : arr) keys.insert(v.toString());
        m_lockedChats = keys;
        m_channelList->setLockedChats(keys);
    });
}

void MainWindow::onHeartbeat()
{
    if (m_ws && m_ws->isConnected()) {
        m_ws->sendMessage(Protocol::Messages::makeHeartbeat());
    }
}

// --- Navigation ---

void MainWindow::onServerSelected(const QString& serverId)
{
    m_currentServerId = serverId;
    m_currentChannelId.clear();
    m_currentDmId.clear();

    for (const Server& s : m_servers) {
        if (s.id == serverId) {
            m_channelList->setServerName(s.name);
            updateWindowTitle(s.name);
            break;
        }
    }

    refreshChannels(serverId);
    updateServerSettingsVisibility();

    // Prime the members panel with this server's roster (context switches
    // immediately, the list fills in when the request completes).
    m_membersPanel->setServerMembers(QJsonArray(), serverId);
    loadServerMembers(serverId);

    // Select first text channel
    if (m_channelsByServer.contains(serverId)) {
        for (const Channel& c : m_channelsByServer[serverId]) {
            if (c.type == ChannelType::Text) {
                onChannelSelected(c.id);
                return;
            }
        }
    }
}

void MainWindow::onChannelSelected(const QString& channelId)
{
    // Locked chats ask for confirmation once; after that the 20-minute window
    // lets this and every other locked chat open without asking again.
    if (m_lockedChats.contains("ch:" + channelId) && !sudoActive()) {
        const QString previous = m_currentChannelId;
        ensureSudo("This chat is locked. Confirm it's you to open it.",
                   [this, channelId]() { onChannelSelected(channelId); },
                   [this, previous]() {
                       if (!previous.isEmpty()) m_channelList->selectChannel(previous);
                   });
        return;
    }

    m_currentChannelId = channelId;
    m_currentDmId.clear();
    Settings::instance().setLastChannelId(channelId);

    for (const Channel& c : m_channelsByServer[m_currentServerId]) {
        if (c.id == channelId) {
            m_chatView->setChannelName(c.name, c.topic);
            updateWindowTitle(c.name);
            break;
        }
    }

    m_chatView->clearMessages();
    loadChannelMessages(channelId);
}

void MainWindow::onDmSelected(const QString& dmId)
{
    if (m_lockedChats.contains("dm:" + dmId) && !sudoActive()) {
        ensureSudo("This conversation is locked. Confirm it's you to open it.",
                   [this, dmId]() { onDmSelected(dmId); });
        return;
    }

    m_currentDmId = dmId;
    m_currentChannelId.clear();

    // DM context: the right panel falls back to the friends list.
    m_membersPanel->clearServerContext();

    m_chatView->setChannelName("Direct Message", "");
    updateWindowTitle("DM");
    m_chatView->clearMessages();
    loadDMMessages(dmId);
}

void MainWindow::onAddServerClicked()
{
    QMessageBox box(this);
    box.setWindowTitle("Add a server");
    box.setText("Create your own server, or join a friend's server with an invite code.");

    QPushButton* createBtn = box.addButton("Create a server", QMessageBox::AcceptRole);
    QPushButton* joinBtn = box.addButton("Join with code", QMessageBox::ActionRole);
    box.addButton(QMessageBox::Cancel);
    box.exec();

    if (box.clickedButton() == createBtn) {
        createServerFlow();
    } else if (box.clickedButton() == joinBtn) {
        bool ok = false;
        const QString code = QInputDialog::getText(this, "Join a server",
            "Invite code:", QLineEdit::Normal, QString(), &ok);
        if (!ok || code.trimmed().isEmpty()) return;

        m_api->setAccessToken(m_accessToken);
        m_api->joinServer(code.trimmed(), [this](const QJsonObject& resp, const QString& error) {
            if (!error.isEmpty()) {
                QMessageBox::warning(this, "Could not join", error);
                return;
            }
            statusBar()->showMessage("Joined " + resp["name"].toString());
            refreshServers();
        });
    }
}

void MainWindow::onMembersClicked()
{
    if (m_currentServerId.isEmpty()) {
        statusBar()->showMessage("Pick a server first");
        return;
    }

    QString name = "Server";
    QString ownerId;
    for (const Server& s : m_servers) {
        if (s.id == m_currentServerId) {
            name = s.name;
            ownerId = s.ownerId;
            break;
        }
    }

    MembersDialog* dlg = new MembersDialog(m_api, m_currentServerId, name, ownerId,
                                           m_currentUserId, nullptr);
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    connect(dlg, &MembersDialog::membershipChanged, this, [this]() { refreshServers(); });
    connect(this, &MainWindow::presenceChanged, dlg, &MembersDialog::updatePresence);
    dlg->show();
    dlg->raise();
    dlg->activateWindow();
}

void MainWindow::onInviteClicked()
{
    if (m_currentServerId.isEmpty()) {
        statusBar()->showMessage("Pick a server first");
        return;
    }

    QString name = "Server";
    QString ownerId;
    for (const Server& s : m_servers) {
        if (s.id == m_currentServerId) {
            name = s.name;
            ownerId = s.ownerId;
            break;
        }
    }

    InvitesDialog* dlg = new InvitesDialog(m_api, m_currentServerId, name, ownerId,
                                           m_currentUserId, nullptr);
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    dlg->show();
    dlg->raise();
    dlg->activateWindow();
}

void MainWindow::onChatActionRequested(const QString& chatKey, const QString& action)
{
    const bool isChannel = chatKey.startsWith("ch:");

    if (action == "lock") {
        m_api->setAccessToken(m_accessToken);
        m_api->setChatLock(chatKey, true, [this, chatKey](const QJsonObject&, const QString& error) {
            if (!error.isEmpty()) {
                statusBar()->showMessage("Lock failed: " + error);
                return;
            }
            m_lockedChats.insert(chatKey);
            m_channelList->setLockedChats(m_lockedChats);
            statusBar()->showMessage("Locked — opening it will ask you to confirm it's you (valid 20 minutes)");
        });
        return;
    }

    if (action == "unlock") {
        ensureSudo("Unlocking a locked chat is a sensitive action.",
                   [this, chatKey]() {
            m_api->setAccessToken(m_accessToken);
            m_api->setChatLock(chatKey, false, [this, chatKey](const QJsonObject&, const QString& error) {
                if (!error.isEmpty()) {
                    statusBar()->showMessage("Unlock failed: " + error);
                    return;
                }
                m_lockedChats.remove(chatKey);
                m_channelList->setLockedChats(m_lockedChats);
                statusBar()->showMessage("Unlocked");
            });
        });
        return;
    }

    if (action == "clear") {
        QMessageBox::StandardButton answer = QMessageBox::question(this, "Clear chat",
            QString("Clear this %1 for you only?\n\nThe history is hidden for your account — "
                    "other people still see all messages.")
                .arg(isChannel ? "channel" : "conversation"),
            QMessageBox::Yes | QMessageBox::No);
        if (answer != QMessageBox::Yes) return;

        ensureSudo("Clearing a chat is a sensitive action.", [this, chatKey, isChannel]() {
            m_api->setAccessToken(m_accessToken);
            auto onDone = [this, chatKey](const QJsonObject&, const QString& error) {
                if (!error.isEmpty()) {
                    statusBar()->showMessage("Clear failed: " + error);
                    return;
                }
                statusBar()->showMessage("Cleared for you");
                const QString id = chatKey.mid(3);
                if (chatKey.startsWith("ch:") && m_currentChannelId == id) {
                    m_chatView->clearMessages();
                    loadChannelMessages(id);
                } else if (chatKey.startsWith("dm:") && m_currentDmId == id) {
                    m_chatView->clearMessages();
                    loadDMMessages(id);
                }
            };
            if (isChannel) m_api->clearChannel(chatKey.mid(3), onDone);
            else m_api->clearDM(chatKey.mid(3), onDone);
        });
    }
}

void MainWindow::createServerFlow()
{
    bool ok;
    QString name = QInputDialog::getText(this, "Create Server", "Server name:", QLineEdit::Normal, "", &ok);
    if (!ok || name.trimmed().isEmpty()) return;

    if (!m_ws || !m_ws->isConnected()) {
        statusBar()->showMessage("Not connected to the server — is the backend running?");
        return;
    }
    m_ws->sendRequest(Protocol::Messages::makeServerCreate(name, "", ""),
        [this](const Protocol::BaseMessage& resp) {
            if (resp.type != Protocol::MessageType::Error) {
                refreshServers();
            } else {
                statusBar()->showMessage("Failed to create server: " + resp.payload["message"].toString());
            }
        });
}

void MainWindow::onCreateChannelClicked()
{
    if (m_currentServerId.isEmpty()) return;
    bool ok;
    QString name = QInputDialog::getText(this, "Create Channel", "Channel name:", QLineEdit::Normal, "", &ok);
    if (!ok || name.trimmed().isEmpty()) return;

    if (!m_ws || !m_ws->isConnected()) return;
    m_ws->sendRequest(Protocol::Messages::makeChannelCreate(m_currentServerId, name, 0, ""),
        [this](const Protocol::BaseMessage& resp) {
            if (resp.type != Protocol::MessageType::Error) {
                refreshChannels(m_currentServerId);
            }
        });
}

void MainWindow::onCreateDMClicked()
{
    if (!m_ws || !m_ws->isConnected()) return;

    bool ok;
    QString username = QInputDialog::getText(this, "New Direct Message", "Username:", QLineEdit::Normal, "", &ok);
    if (!ok || username.trimmed().isEmpty()) return;

    m_ws->sendRequest(Protocol::Messages::makeUserSearch(username),
        [this](const Protocol::BaseMessage& resp) {
            if (resp.type == Protocol::MessageType::Error) return;
            QJsonArray users = resp.payload["users"].toArray();
            if (users.isEmpty()) return;
            QString userId = users.first().toObject()["id"].toString();
            if (userId.isEmpty()) return;
            openDmWithUser(userId);
        });
}

void MainWindow::openDmWithUser(const QString& userId)
{
    if (!m_ws || !m_ws->isConnected() || userId.isEmpty()) return;
    m_ws->sendRequest(Protocol::Messages::makeDmCreate(userId),
        [this](const Protocol::BaseMessage& dmResp) {
            if (dmResp.type != Protocol::MessageType::Error) {
                const QString dmId = dmResp.payload["id"].toString();
                if (!dmId.isEmpty()) {
                    refreshDMs();
                    onDmSelected(dmId);
                }
            }
        });
}

// --- Messaging ---

void MainWindow::onSendMessage(const QString& content, const QString& replyToId)
{
    if (!m_ws || !m_ws->isConnected()) {
        statusBar()->showMessage("Not connected — is the backend running?");
        return;
    }

    // The chat view clears this the moment send is pressed; grab it now.
    const QJsonObject attach = m_chatView->takePendingAttachment();

    if (!m_currentDmId.isEmpty()) {
        m_ws->sendRequest(Protocol::Messages::makeDmSend(m_currentDmId, content, replyToId, attach),
            [](const Protocol::BaseMessage&) {});
    } else if (!m_currentChannelId.isEmpty()) {
        m_ws->sendRequest(Protocol::Messages::makeMessageSend(m_currentChannelId, content, replyToId, {}, attach),
            [](const Protocol::BaseMessage&) {});
    } else {
        m_chatView->setPendingAttachment(attach, attach["filename"].toString()); // keep it
        statusBar()->showMessage("No channel selected — create a server with the + button in the left sidebar");
        QMessageBox::information(this, "No channel selected",
            "Pick a channel before sending a message.\n\n"
            "• Click + in the far-left sidebar to create a server (you'll get a #general channel automatically)\n"
            "• Or click + next to DIRECT MESSAGES to start a DM");
    }
}

void MainWindow::onAttachRequested()
{
    if (!m_api) return;
    const QString path = QFileDialog::getOpenFileName(this, "Attach a file", QString(),
        "Images (*.png *.jpg *.jpeg *.gif *.webp *.bmp);;All files (*.*)");
    if (path.isEmpty()) return;

    QFile f(path);
    if (!f.open(QIODevice::ReadOnly)) {
        statusBar()->showMessage("Could not read that file", 8000);
        return;
    }
    const QByteArray data = f.readAll();
    if (data.size() > 10 * 1024 * 1024) {
        QMessageBox::warning(this, "Attach a file", "Files are limited to 10 MB.");
        return;
    }
    const QFileInfo info(path);
    const QString mime = QMimeDatabase().mimeTypeForFile(path).name();
    statusBar()->showMessage("Uploading " + info.fileName() + "…");

    m_api->setAccessToken(m_accessToken);
    m_api->uploadAttachment(data, info.fileName(), mime,
        [this](const QJsonObject& resp, const QString& error) {
            if (!error.isEmpty()) {
                statusBar()->showMessage("Upload failed: " + error, 8000);
                return;
            }
            m_chatView->setPendingAttachment(resp, resp["filename"].toString());
            statusBar()->showMessage("Attached — type a caption and press Enter (or just Enter to send)", 6000);
        });
}

void MainWindow::onEditMessage(const QString& messageId, const QString& content)
{
    if (!m_ws || !m_ws->isConnected()) return;
    m_ws->sendRequest(Protocol::Messages::makeMessageEdit(messageId, content),
        [](const Protocol::BaseMessage&) {});
}

void MainWindow::onDeleteMessage(const QString& messageId)
{
    if (!m_ws || !m_ws->isConnected()) return;

    QMessageBox::StandardButton confirm = QMessageBox::question(this, "Delete Message",
        "Are you sure you want to delete this message?",
        QMessageBox::Yes | QMessageBox::No);

    if (confirm == QMessageBox::Yes) {
        m_ws->sendRequest(Protocol::Messages::makeMessageDelete(messageId),
            [](const Protocol::BaseMessage&) {});
    }
}

void MainWindow::onReaction(const QString& messageId, const QString& emoji)
{
    if (!m_ws || !m_ws->isConnected()) return;
    m_ws->sendRequest(Protocol::Messages::makeMessageReactionAdd(messageId, emoji),
        [](const Protocol::BaseMessage&) {});
}

void MainWindow::onRemoveReaction(const QString& messageId, const QString& emoji)
{
    if (!m_ws || !m_ws->isConnected()) return;
    m_ws->sendRequest(Protocol::Messages::makeMessageReactionRemove(messageId, emoji),
        [](const Protocol::BaseMessage&) {});
}

void MainWindow::onTypingStarted()
{
    if (!m_ws || !m_ws->isConnected()) return;
    if (!m_currentChannelId.isEmpty()) {
        m_ws->sendMessage(Protocol::Messages::makeTypingStart(m_currentChannelId));
    }
    m_typingTimer->start();
}

void MainWindow::onTypingStopped()
{
    if (!m_ws || !m_ws->isConnected()) return;
    if (!m_currentChannelId.isEmpty()) {
        m_ws->sendMessage(Protocol::Messages::makeTypingStop(m_currentChannelId));
    }
}

// --- Data loading ---

void MainWindow::refreshServers()
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getServers([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            statusBar()->showMessage("Failed to load servers: " + error);
            return;
        }
        m_servers.clear();
        QJsonArray arr = resp["servers"].toArray();
        for (const QJsonValue& v : arr) {
            m_servers.append(Server::fromJson(v.toObject()));
        }
        m_serverList->setServers(m_servers);
        statusBar()->showMessage(QString("%1 server(s) loaded").arg(m_servers.size()));

        if (!m_servers.isEmpty()) {
            if (m_currentServerId.isEmpty()) {
                onServerSelected(m_servers.first().id);
            }
        } else if (!m_promptedCreateServer) {
            // First login with no servers: guide the user straight into creating one
            m_promptedCreateServer = true;
            QMessageBox::StandardButton answer = QMessageBox::question(this, "Welcome to ChatApp",
                "You aren't in any servers yet.\n\nCreate your first server now?\n"
                "(a #general channel will be created automatically)",
                QMessageBox::Yes | QMessageBox::No);
            if (answer == QMessageBox::Yes) {
                createServerFlow();
            }
        }
    });
}

void MainWindow::refreshChannels(const QString& serverId)
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getChannels(serverId, [this, serverId](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        QVector<Channel> channels;
        QJsonArray arr = resp["channels"].toArray();
        for (const QJsonValue& v : arr) {
            channels.append(Channel::fromJson(v.toObject()));
        }
        m_channelsByServer[serverId] = channels;
        if (serverId == m_currentServerId) {
            m_channelList->setChannels(channels);
            // Auto-select the first text channel if none is selected yet
            if (m_currentChannelId.isEmpty() && m_currentDmId.isEmpty()) {
                for (const Channel& c : channels) {
                    if (c.type == ChannelType::Text) {
                        onChannelSelected(c.id);
                        break;
                    }
                }
            }
        }
    });
}

void MainWindow::refreshDMs()
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getDMs([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return; // DM list is best-effort
        QVector<DM> dms;
        QJsonArray arr = resp["dms"].toArray();
        for (const QJsonValue& v : arr) {
            dms.append(DM::fromJson(v.toObject()));
        }
        m_dmsCache = dms;
        m_channelList->setDMs(dms, m_currentUserId);
    });
}

void MainWindow::loadChannelMessages(const QString& channelId)
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getMessages(channelId, 100, "", [this, channelId](const QJsonObject& resp, const QString& error) {
        if (error == "2FA_REQUIRED") {
            // Locked (possibly from another device) — confirm here too, then retry.
            ensureSudo("This chat is locked. Confirm it's you to open it.",
                       [this, channelId]() { m_chatView->clearMessages(); loadChannelMessages(channelId); });
            return;
        }
        if (!error.isEmpty()) return;
        QJsonArray arr = resp["messages"].toArray();
        for (const QJsonValue& v : arr) {
            Message m = Message::fromJson(v.toObject());
            m.isOwn = (m.authorId == m_currentUserId);
            m_chatView->addMessage(m);
            m_messagesByChannel[channelId].append(m);
        }
    });
}

void MainWindow::loadDMMessages(const QString& dmId)
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getDMMessages(dmId, 100, "", [this, dmId](const QJsonObject& resp, const QString& error) {
        if (error == "2FA_REQUIRED") {
            ensureSudo("This conversation is locked. Confirm it's you to open it.",
                       [this, dmId]() { m_chatView->clearMessages(); loadDMMessages(dmId); });
            return;
        }
        if (!error.isEmpty()) return;
        QJsonArray arr = resp["messages"].toArray();
        QString lastId;
        for (const QJsonValue& v : arr) {
            Message m = Message::fromJson(v.toObject());
            m.isOwn = (m.authorId == m_currentUserId);
            m_chatView->addMessage(m);
            lastId = m.id;
        }

        // "Seen" receipts: the other participant's last read time.
        const QJsonArray reads = resp["reads"].toArray();
        for (const QJsonValue& v : reads) {
            const QJsonObject r = v.toObject();
            if (r["user_id"].toString() == m_currentUserId) continue;
            const QDateTime when = QDateTime::fromString(r["read_at"].toString(), Qt::ISODateWithMs);
            if (when.isValid()) m_dmReadAt[dmId] = when;
        }
        if (m_dmReadAt.contains(dmId)) {
            m_chatView->setDmSeenUpTo(m_dmReadAt.value(dmId));
        }

        // Opening the conversation counts as reading it.
        if (!lastId.isEmpty()) {
            m_api->setAccessToken(m_accessToken);
            m_api->markDmRead(dmId, lastId, [](const QJsonObject&, const QString&) {});
        }
    });
}

void MainWindow::onDmReadReceived(const QString& dmId, const QString& userId, const QString& readAt)
{
    if (userId == m_currentUserId) return;  // our own echo
    const QDateTime when = QDateTime::fromString(readAt, Qt::ISODateWithMs);
    m_dmReadAt[dmId] = when.isValid() ? when : QDateTime::currentDateTimeUtc();
    if (dmId == m_currentDmId) {
        m_chatView->setDmSeenUpTo(m_dmReadAt.value(dmId));
    }
}

// --- Friends / search / notifications / server settings ---

void MainWindow::onFriendsClicked()
{
    FriendsDialog* dlg = new FriendsDialog(m_api, this);
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    connect(dlg, &FriendsDialog::openDmRequested, this, &MainWindow::openDmWithUser);
    connect(this, &MainWindow::presenceChanged, dlg, &FriendsDialog::updatePresence);
    dlg->show();
    dlg->raise();
    dlg->activateWindow();
}

void MainWindow::onSearchClicked()
{
    openSearch();
}

void MainWindow::openSearch(const QString& query)
{
    SearchDialog* dlg = new SearchDialog(m_ws, this);
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    dlg->setContextResolver([this](const QString& channelId, const QString& dmId) {
        return resolveChatContext(channelId, dmId);
    });
    connect(dlg, &SearchDialog::jumpRequested, this,
            [this](const QString& channelId, const QString& dmId, const QString&) {
        jumpToChat(channelId, dmId);
    });
    if (!query.isEmpty()) dlg->prefill(query);
    dlg->show();
    dlg->raise();
    dlg->activateWindow();
}

void MainWindow::loadFriendsPanel()
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getFriends([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return; // best effort
        m_membersPanel->setFriends(resp["friends"].toArray());
    });
}

void MainWindow::loadServerMembers(const QString& serverId)
{
    if (!m_api || serverId.isEmpty()) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getServerMembers(serverId, [this, serverId](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        if (serverId == m_currentServerId) {
            m_membersPanel->setServerMembers(resp["members"].toArray(), serverId);
        }
    });
}

void MainWindow::onNotificationsClicked()
{
    NotificationCenterDialog* dlg = new NotificationCenterDialog(m_api, this);
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    connect(dlg, &NotificationCenterDialog::unreadCleared, this, [this]() {
        m_unreadNotifications = 0;
        m_channelList->setNotificationCount(0);
    });
    connect(dlg, &NotificationCenterDialog::jumpRequested, this,
            [this](const QString& channelId, const QString& dmId) {
        jumpToChat(channelId, dmId);
    });
    connect(dlg, &NotificationCenterDialog::friendRequestClicked, this, &MainWindow::onFriendsClicked);
    dlg->show();
    dlg->raise();
    dlg->activateWindow();
}

void MainWindow::onServerSettingsClicked()
{
    Server current;
    bool found = false;
    for (const Server& s : m_servers) {
        if (s.id == m_currentServerId) { current = s; found = true; break; }
    }
    if (!found) {
        statusBar()->showMessage("Pick a server first");
        return;
    }
    if (current.ownerId != m_currentUserId) {
        statusBar()->showMessage("Only the owner can change server settings");
        return;
    }

    ServerSettingsDialog* dlg = new ServerSettingsDialog(m_api, current, this);
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    connect(dlg, &ServerSettingsDialog::serverChanged, this, [this]() { refreshServers(); });
    connect(dlg, &ServerSettingsDialog::serverDeleted, this, [this](const QString& serverId) {
        statusBar()->showMessage("Server deleted");
        if (m_currentServerId == serverId) {
            m_currentServerId.clear();
            m_currentChannelId.clear();
            m_currentDmId.clear();
            m_chatView->clearMessages();
            m_chatView->setChannelName("No channel", "");
            m_channelList->setServerName("Server");
            m_channelList->setChannels({});
        }
        refreshServers();
    });
    dlg->show();
    dlg->raise();
    dlg->activateWindow();
}

void MainWindow::updateServerSettingsVisibility()
{
    bool isOwner = false;
    for (const Server& s : m_servers) {
        if (s.id == m_currentServerId) { isOwner = (s.ownerId == m_currentUserId); break; }
    }
    m_channelList->setServerSettingsVisible(isOwner);
}

void MainWindow::jumpToChat(const QString& channelId, const QString& dmId)
{
    if (!channelId.isEmpty()) {
        for (auto it = m_channelsByServer.constBegin(); it != m_channelsByServer.constEnd(); ++it) {
            for (const Channel& c : it.value()) {
                if (c.id == channelId) {
                    if (m_currentServerId != it.key()) onServerSelected(it.key());
                    onChannelSelected(channelId);
                    return;
                }
            }
        }
        statusBar()->showMessage("That channel hasn't been loaded yet — open its server first");
    } else if (!dmId.isEmpty()) {
        onDmSelected(dmId);
    }
}

QString MainWindow::resolveChatContext(const QString& channelId, const QString& dmId)
{
    if (!channelId.isEmpty()) {
        for (auto it = m_channelsByServer.constBegin(); it != m_channelsByServer.constEnd(); ++it) {
            for (const Channel& c : it.value()) {
                if (c.id == channelId) {
                    QString serverName;
                    for (const Server& s : m_servers) {
                        if (s.id == it.key()) { serverName = s.name; break; }
                    }
                    return QString("#%1 — %2").arg(c.name, serverName.isEmpty() ? QStringLiteral("server") : serverName);
                }
            }
        }
        return QStringLiteral("a channel");
    }
    if (!dmId.isEmpty()) {
        for (const DM& d : m_dmsCache) {
            if (d.id == dmId) return "DM with " + d.displayName(m_currentUserId);
        }
        return QStringLiteral("a DM");
    }
    return QString();
}

void MainWindow::refreshNotificationBadge()
{
    if (!m_api) return;
    m_api->setAccessToken(m_accessToken);
    m_api->getNotifications([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        int unread = 0;
        const QJsonArray arr = resp["notifications"].toArray();
        for (const QJsonValue& v : arr) {
            if (!v.toObject()["read"].toBool()) ++unread;
        }
        m_unreadNotifications = unread;
        m_channelList->setNotificationCount(unread);
    });
}

void MainWindow::notifyDesktop(const QString& title, const QString& body, bool sound)
{
    Settings& s = Settings::instance();
    if (sound && s.enableSounds()) QApplication::beep();
    if (!s.enableNotifications()) return;
    if (isActiveWindow()) return;  // the user is already looking at the app

    if (!m_tray) {
        if (!QSystemTrayIcon::isSystemTrayAvailable()) return;
        QPixmap pm(32, 32);
        pm.fill(Qt::transparent);
        QPainter p(&pm);
        p.setRenderHint(QPainter::Antialiasing);
        p.setBrush(QColor("#5865f2"));
        p.setPen(Qt::NoPen);
        p.drawRoundedRect(0, 0, 32, 32, 8, 8);
        p.setPen(Qt::white);
        QFont f = p.font();
        f.setBold(true);
        f.setPointSize(14);
        p.setFont(f);
        p.drawText(pm.rect(), Qt::AlignCenter, "C");
        m_tray = new QSystemTrayIcon(QIcon(pm), this);
        connect(m_tray, &QSystemTrayIcon::activated, this, [this](QSystemTrayIcon::ActivationReason r) {
            if (r == QSystemTrayIcon::Trigger) {
                showNormal();
                activateWindow();
            }
        });
        m_tray->setToolTip("ChatApp");
        m_tray->show();
    }
    m_tray->showMessage(title, body, QSystemTrayIcon::Information, 5000);
}

void MainWindow::updateWindowTitle(const QString& context)
{
    setWindowTitle(QString("%1 - ChatApp | net_fix.co").arg(context));
}

void MainWindow::onLogout()
{
    ++m_wsConnectSeq;  // cancel any in-flight ticket request
    if (m_ws) { m_ws->disconnect(); m_ws->deleteLater(); m_ws = nullptr; }
    if (m_heartbeatTimer) m_heartbeatTimer->stop();
    if (m_accountDialog) {
        // Rebuild per session: the dialog shows this user's devices.
        m_accountDialog->deleteLater();
        m_accountDialog = nullptr;
    }
    m_currentUserId.clear();
    m_currentUsername.clear();
    m_currentServerId.clear();
    m_currentChannelId.clear();
    m_currentDmId.clear();
    m_accessToken.clear();
    m_refreshToken.clear();
    m_temp2faToken.clear();
    m_servers.clear();
    m_lockedChats.clear();
    m_sudoUntil = QDateTime();
    m_presence.clear();
    m_dmReadAt.clear();
    m_dmsCache.clear();
    m_unreadNotifications = 0;
    m_membersPanel->clearAll();
    m_channelList->setNotificationCount(0);
    m_channelList->setServerSettingsVisible(false);
    m_channelList->setUser("", "Offline");
    m_loginWidget->resetToLogin();
    showLogin();
}

void MainWindow::onSettingsClicked()
{
    if (!m_accountDialog) {
        m_accountDialog = new AccountDialog(m_api, m_currentUsername, this);
        connect(m_accountDialog, &AccountDialog::deactivateRequested,
                this, &MainWindow::onDeactivateRequested);
        connect(m_accountDialog, &AccountDialog::currentDeviceRevoked, this, [this]() {
            Settings::instance().setTrustedToken(m_currentUsername, "");
            statusBar()->showMessage("This device was forgotten — 2FA will be asked at the next login");
        });
    }
    m_accountDialog->show();
    m_accountDialog->raise();
    m_accountDialog->activateWindow();
}

void MainWindow::onDeactivateRequested()
{
    QMessageBox::StandardButton answer = QMessageBox::warning(this, "Deactivate account",
        "Deactivating your account signs you out everywhere and blocks all future logins.\n\n"
        "Your data stays on the server, but the account can no longer be used.\n\n"
        "Deactivate now?",
        QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
    if (answer != QMessageBox::Yes) return;

    const QString username = m_currentUsername;
    ensureSudo("Deactivating your account is a sensitive action.", [this, username]() {
        m_api->setAccessToken(m_accessToken);
        m_api->deactivateAccount([this, username](const QJsonObject&, const QString& error) {
            if (!error.isEmpty()) {
                QMessageBox::warning(this, "Deactivate", error);
                return;
            }
            Settings::instance().setTrustedToken(username, "");
            if (m_accountDialog) m_accountDialog->close();
            QMessageBox::information(this, "Account deactivated",
                "Your account has been deactivated. You have been signed out.");
            onLogout();
        });
    });
}

void MainWindow::promptReactivate(const QString& username, const QString& password)
{
    m_loginWidget->setLoading(false);

    const auto answer = QMessageBox::question(this, "Account deactivated",
        "This account is deactivated.\n\nReactivate it now? You confirm with a 2FA code.",
        QMessageBox::Yes | QMessageBox::No, QMessageBox::Yes);
    if (answer != QMessageBox::Yes) {
        m_loginWidget->showError("This account has been deactivated");
        return;
    }

    m_api->reactivateStart(username, password, [this, username, password](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            m_loginWidget->showError(error);
            return;
        }
        const QString method = resp["method"].toString("email");
        QString prompt;
        if (method == "totp") {
            prompt = "Enter the 6-digit code from your authenticator app (or a backup code):";
        } else if (resp["delivery_failed"].toBool()) {
            prompt = "We couldn't send the email code. Try again later, or ask the "
                     "server administrator for help.\n\nEnter a code if you have one:";
        } else {
            prompt = QString("We emailed a code to %1.\n\nEnter it below:")
                         .arg(resp["masked_email"].toString());
        }
        if (resp["code_never_expires"].toBool()) {
            const QString dev = resp["dev_code"].toString();
            if (!dev.isEmpty()) {
                prompt += QString("\n\n(Developer code — never expires: %1)").arg(dev);
            }
        }

        bool ok = false;
        const QString code = QInputDialog::getText(this, "Reactivate account", prompt,
                                                   QLineEdit::Normal, QString(), &ok);
        if (!ok || code.trimmed().isEmpty()) return;

        m_api->reactivateVerify(username, password, code.trimmed(),
                                [this, username](const QJsonObject&, const QString& verifyError) {
            if (!verifyError.isEmpty()) {
                m_loginWidget->showError(verifyError);
                return;
            }
            QMessageBox::information(this, "Account reactivated",
                QString("Welcome back, %1! Sign in again with your password.").arg(username));
            m_loginWidget->resetToLogin();
        });
    });
}

void MainWindow::closeEvent(QCloseEvent* event)
{
    Settings& s = Settings::instance();
    if (!isMinimized())
        s.setWindowGeometry(saveGeometry());
    s.setWindowState(saveState());
    s.sync();

    if (m_ws) m_ws->disconnect();
    QMainWindow::closeEvent(event);
}
