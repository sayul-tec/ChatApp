#ifndef MAINWINDOW_H
#define MAINWINDOW_H

#include <QMainWindow>
#include <QStackedWidget>
#include <QVector>
#include <QMap>
#include <QSet>
#include <QDateTime>
#include <QSplitter>
#include <QCloseEvent>
#include <functional>

#include "../network/WebSocketClient.h"
#include "../network/ApiClient.h"
#include "../models/Server.h"
#include "../models/Channel.h"
#include "../models/Message.h"
#include "../models/DM.h"
#include "../models/User.h"

class ServerListWidget;
class ChannelListWidget;
class ChatViewWidget;
class MembersPanelWidget;
class LoginWidget;
class RegisterWidget;
class AccountDialog;
class FriendsDialog;
class NotificationCenterDialog;
class SearchDialog;
class QTimer;
class QLabel;
class QSystemTrayIcon;

class MainWindow : public QMainWindow
{
    Q_OBJECT

public:
    explicit MainWindow(QWidget *parent = nullptr);
    ~MainWindow() override = default;

signals:
    // Live presence broadcast (drives the dots in member/friend windows).
    void presenceChanged(const QString& userId, const QString& status);

protected:
    void closeEvent(QCloseEvent* event) override;

private slots:
    // Auth
    void onLoginRequested(const QString& username, const QString& password);
    void onRegisterRequested(const QString& username, const QString& email, const QString& password);
    void onAuthSuccess();
    void showLogin();
    void onLogout();
    void onTwoFactorRequested(const QString& code);
    void onTwoFactorResendRequested();
    void onTwoFactorCancelled();
    void onSettingsClicked();
    void onDeactivateRequested();

    // Navigation
    void onServerSelected(const QString& serverId);
    void onChannelSelected(const QString& channelId);
    void onDmSelected(const QString& dmId);
    void onAddServerClicked();
    void onCreateChannelClicked();
    void onCreateDMClicked();
    void onMembersClicked();
    void onInviteClicked();
    void onFriendsClicked();
    void onSearchClicked();
    void onNotificationsClicked();
    void onServerSettingsClicked();
    // Lock / unlock / clear from the channel list context menu.
    void onChatActionRequested(const QString& chatKey, const QString& action);

    // Messaging
    void onSendMessage(const QString& content, const QString& replyToId);
    void onAttachRequested();
    void onEditMessage(const QString& messageId, const QString& content);
    void onDeleteMessage(const QString& messageId);
    void onReaction(const QString& messageId, const QString& emoji);
    void onRemoveReaction(const QString& messageId, const QString& emoji);
    void onTypingStarted();
    void onTypingStopped();

    // WebSocket events
    void onWsConnected();
    void onWsDisconnected(const QString& reason);
    void onWsError(const QString& error);
    void onRawMessage(const Protocol::BaseMessage& msg);
    void onMessageInfo(const Protocol::MessageInfo& info);
    void onMessageUpdatedInfo(const Protocol::MessageInfo& info);
    void onMessageDeleted(const QString& messageId, const QString& channelId);
    void onChannelCreated(const Protocol::ChannelInfo& info);
    void onChannelDeleted(const QString& channelId);
    void onServerList(const QList<Protocol::ServerInfo>& servers);
    void onChannelList(const QString& serverId, const QList<Protocol::ChannelInfo>& channels);
    void onTypingEvent(const QString& channelId, const QString& userId, const QString& username);
    void onTypingStopEvent(const QString& channelId, const QString& userId);
    void onPresenceUpdate(const Protocol::UserInfo& user);
    void onReactionAdded(const QString& messageId, const Protocol::ReactionInfo& reaction);
    void onReactionRemoved(const QString& messageId, const QString& emoji, const QString& userId,
                           const Protocol::ReactionInfo& reaction);
    void onServerMemberLeft(const QString& serverId, const QString& userId);
    void onNotification(const QString& title, const QString& body, const QJsonObject& data);
    void onDmReadReceived(const QString& dmId, const QString& userId, const QString& readAt);
    void onHeartbeat();

private:
    void setupUI();
    void connectSignals();
    void connectSignalsWS();
    // Requests a fresh single-use WS ticket and opens the socket with it.
    void connectWebSocket(bool resetBackoff = true);
    void finishTwoFactor(const QJsonObject& resp, const QString& error);
    void createServerFlow();
    void loadChannelMessages(const QString& channelId);
    void loadDMMessages(const QString& dmId);
    void refreshServers();
    void refreshChannels(const QString& serverId);
    void refreshDMs();
    void refreshLocks();
    void updateWindowTitle(const QString& context);

    // New-batch helpers
    void openDmWithUser(const QString& userId);
    void jumpToChat(const QString& channelId, const QString& dmId);
    QString resolveChatContext(const QString& channelId, const QString& dmId);
    void refreshNotificationBadge();
    void notifyDesktop(const QString& title, const QString& body, bool sound);
    void updateServerSettingsVisibility();

    // Right-hand members panel feeds
    void loadFriendsPanel();
    void loadServerMembers(const QString& serverId);

    // Global search (the header search box passes its text in).
    void openSearch(const QString& query = QString());

    // Sensitive-action confirmation (20-minute window)
    bool sudoActive() const;
    void ensureSudo(const QString& reason, std::function<void()> action,
                    std::function<void()> onCancel = nullptr);
    void updateSudoFromResponse(const QJsonObject& resp);
    void showToast(const QString& text);

    // Deactivated accounts: offer to bring the account back from the login page.
    void promptReactivate(const QString& username, const QString& password);

    // Core
    WebSocketClient* m_ws = nullptr;
    ApiClient* m_api = nullptr;
    QTimer* m_heartbeatTimer = nullptr;
    QTimer* m_typingTimer = nullptr;
    int m_wsConnectSeq = 0;   // invalidates stale ticket callbacks

    // State
    QString m_currentUserId;
    QString m_currentUsername;
    QString m_currentServerId;
    QString m_currentChannelId;
    QString m_currentDmId;
    QString m_accessToken;
    QString m_refreshToken;
    QVector<Server> m_servers;
    QMap<QString, QVector<Channel>> m_channelsByServer;
    QMap<QString, QVector<Message>> m_messagesByChannel;
    QMap<QString, QStringList> m_typingUsers;
    QString m_replyToId;
    QString m_temp2faToken;
    QString m_2faMethod = "totp";
    bool m_promptedCreateServer = false;
    bool m_rememberMe = false;
    QSet<QString> m_lockedChats;      // "ch:<id>" / "dm:<id>"
    QDateTime m_sudoUntil;            // local mirror of the 20-minute window
    QVector<DM> m_dmsCache;           // last DM list (jump + name resolution)
    QMap<QString, QString> m_presence;     // userId -> status
    QMap<QString, QDateTime> m_dmReadAt;   // dmId -> other side's last read
    int m_unreadNotifications = 0;
    QSystemTrayIcon* m_tray = nullptr;

    // UI - Auth pages
    QStackedWidget* m_authStack = nullptr;
    LoginWidget* m_loginWidget = nullptr;
    RegisterWidget* m_registerWidget = nullptr;

    // UI - Main chat
    QWidget* m_chatPage = nullptr;
    ServerListWidget* m_serverList = nullptr;
    ChannelListWidget* m_channelList = nullptr;
    ChatViewWidget* m_chatView = nullptr;
    MembersPanelWidget* m_membersPanel = nullptr;
    QSplitter* m_splitter = nullptr;
    AccountDialog* m_accountDialog = nullptr;
    QLabel* m_toast = nullptr;
    QTimer* m_toastTimer = nullptr;
};

#endif // MAINWINDOW_H
