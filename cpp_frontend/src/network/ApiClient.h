#ifndef APICLIENT_H
#define APICLIENT_H

#include <QObject>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QUrl>
#include <QJsonObject>
#include <QJsonDocument>
#include <QSslConfiguration>
#include <functional>
#include <QMap>
#include <QStringList>
#include <QTimer>

class ApiClient : public QObject
{
    Q_OBJECT

public:
    explicit ApiClient(QObject *parent = nullptr);
    ~ApiClient() override;

    void setBaseUrl(const QUrl& url);
    void setAccessToken(const QString& token) { m_accessToken = token; }
    void setRefreshToken(const QString& token) { m_refreshToken = token; }
    QString accessToken() const { return m_accessToken; }
    QString refreshToken() const { return m_refreshToken; }

    // Server address configuration.
    // A server.txt file next to the executable overrides the default.
    // It may contain one URL per line: the first reachable one wins, so a
    // primary tunnel can fall back to a second one when it is down.
    // In developer mode the client uses server.lan.txt (or the best local
    // IPv4 address) instead, so it talks to the LAN server, not the tunnel.
    static QString serverOrigin();
    static QString configuredServerOrigin();
    static QStringList configuredServerOrigins();
    static QStringList serverOrigins();
    static void setPreferredOrigin(const QString& origin);
    static QString preferredOrigin();
    static QString lanOrigin();
    static QUrl apiBaseUrl();
    static QUrl websocketUrl();

    // Auth endpoints
    using JsonCallback = std::function<void(const QJsonObject&, const QString& error)>;
    void login(const QString& username, const QString& password, const QString& trustedToken, JsonCallback callback);
    void registerUser(const QString& username, const QString& email, const QString& password, JsonCallback callback);
    void refreshToken(JsonCallback callback);
    void logout(JsonCallback callback);
    void getCurrentUser(JsonCallback callback);
    void updateProfile(const QJsonObject& data, JsonCallback callback);
    void changePassword(const QString& oldPassword, const QString& newPassword, JsonCallback callback);
    void uploadAvatar(const QByteArray& imageData, const QString& fileName, JsonCallback callback);

    // Two-factor authentication
    void loginTwoFactor(const QString& tempToken, const QString& code, bool remember, JsonCallback callback);
    void get2faStatus(JsonCallback callback);
    void setup2fa(JsonCallback callback);
    void enable2fa(const QString& code, JsonCallback callback);
    void disable2fa(const QString& code, JsonCallback callback);

    // Email-code 2FA
    void startEmail2fa(JsonCallback callback);
    void verifyEmail2fa(const QString& code, JsonCallback callback);
    void disableEmail2fa(JsonCallback callback);
    void loginEmailVerify(const QString& tempToken, const QString& code, bool remember, JsonCallback callback);
    void loginEmailResend(const QString& tempToken, JsonCallback callback);

    // Sensitive-action confirmation (the 20-minute window). When an action
    // needs it, the API answers 428 and the client surfaces the special
    // "2FA_REQUIRED" error string.
    void startSudo(JsonCallback callback);
    void verifySudo(const QString& code, JsonCallback callback);

    // Locked / cleared chats + account deactivation
    void getChatLocks(JsonCallback callback);
    void setChatLock(const QString& chatKey, bool locked, JsonCallback callback);
    void clearChannel(const QString& channelId, JsonCallback callback);
    void clearDM(const QString& dmId, JsonCallback callback);
    void deactivateAccount(JsonCallback callback);

    // Reactivating a deactivated account (no auth required)
    void reactivateStart(const QString& username, const QString& password, JsonCallback callback);
    void reactivateVerify(const QString& username, const QString& password, const QString& code, JsonCallback callback);

    // Remembered devices ("remember me")
    void getDevices(const QString& currentToken, JsonCallback callback);
    void revokeDevice(const QString& deviceId, JsonCallback callback);
    void revokeAllDevices(bool keepCurrent, const QString& currentToken, JsonCallback callback);

    // Friendly label stored with a new remembered device, e.g. "DESKTOP (Windows 11)"
    void setDeviceName(const QString& name) { m_deviceName = name; }

    // Server endpoints
    void getServers(JsonCallback callback);
    void createServer(const QJsonObject& data, JsonCallback callback);
    void getServer(const QString& serverId, JsonCallback callback);
    void updateServer(const QString& serverId, const QJsonObject& data, JsonCallback callback);
    void deleteServer(const QString& serverId, JsonCallback callback);
    void joinServer(const QString& inviteCode, JsonCallback callback);
    void leaveServer(const QString& serverId, JsonCallback callback);
    void getServerMembers(const QString& serverId, JsonCallback callback);
    void kickMember(const QString& serverId, const QString& userId, JsonCallback callback);
    void banMember(const QString& serverId, const QString& userId, const QString& reason, JsonCallback callback);
    void createInvite(const QString& serverId, int maxUses, int maxAge, JsonCallback callback);
    void getInvites(const QString& serverId, JsonCallback callback);
    void deleteInvite(const QString& serverId, const QString& code, JsonCallback callback);
    void getBans(const QString& serverId, JsonCallback callback);
    void unbanMember(const QString& serverId, const QString& userId, JsonCallback callback);
    void uploadServerIcon(const QString& serverId, const QByteArray& imageData, const QString& fileName, JsonCallback callback);
    void promoteModerator(const QString& serverId, const QString& userId, JsonCallback callback);
    void demoteModerator(const QString& serverId, const QString& userId, JsonCallback callback);

    // Channel endpoints
    void getChannels(const QString& serverId, JsonCallback callback);
    void createChannel(const QString& serverId, const QJsonObject& data, JsonCallback callback);
    void updateChannel(const QString& channelId, const QJsonObject& data, JsonCallback callback);
    void deleteChannel(const QString& channelId, JsonCallback callback);
    void reorderChannels(const QString& serverId, const QJsonArray& channelIds, JsonCallback callback);

    // Message endpoints
    void getMessages(const QString& channelId, int limit, const QString& beforeId, JsonCallback callback);
    void sendMessage(const QString& channelId, const QJsonObject& data, JsonCallback callback);
    void editMessage(const QString& channelId, const QString& messageId, const QString& content, JsonCallback callback);
    void deleteMessage(const QString& channelId, const QString& messageId, JsonCallback callback);
    void pinMessage(const QString& channelId, const QString& messageId, JsonCallback callback);
    void unpinMessage(const QString& channelId, const QString& messageId, JsonCallback callback);
    void getPinnedMessages(const QString& channelId, JsonCallback callback);
    void searchMessages(const QString& channelId, const QString& query, int limit, JsonCallback callback);
    void addReaction(const QString& channelId, const QString& messageId, const QString& emoji, JsonCallback callback);
    void removeReaction(const QString& channelId, const QString& messageId, const QString& emoji, JsonCallback callback);
    void getReactions(const QString& channelId, const QString& messageId, JsonCallback callback);

    // DM endpoints
    void getDMs(JsonCallback callback);
    void createDM(const QString& userId, JsonCallback callback);
    void getDMMessages(const QString& dmId, int limit, const QString& beforeId, JsonCallback callback);
    void sendDM(const QString& dmId, const QJsonObject& data, JsonCallback callback);
    void closeDM(const QString& dmId, JsonCallback callback);
    void markDmRead(const QString& dmId, const QString& messageId, JsonCallback callback);

    // User endpoints
    void searchUsers(const QString& query, JsonCallback callback);
    void getUser(const QString& userId, JsonCallback callback);
    void sendFriendRequest(const QString& userId, JsonCallback callback);
    void acceptFriendRequest(const QString& userId, JsonCallback callback);
    void rejectFriendRequest(const QString& userId, JsonCallback callback);
    void removeFriend(const QString& userId, JsonCallback callback);
    void blockUser(const QString& userId, JsonCallback callback);
    void unblockUser(const QString& userId, JsonCallback callback);
    void getFriends(JsonCallback callback);
    void getFriendRequests(JsonCallback callback);
    void getBlockedUsers(JsonCallback callback);
    void getUserServers(const QString& userId, JsonCallback callback);

    // Upload
    void uploadFile(const QString& channelId, const QByteArray& fileData, const QString& fileName, const QString& mimeType, JsonCallback callback);
    void uploadAttachment(const QByteArray& fileData, const QString& fileName, const QString& mimeType, JsonCallback callback);

    // Notifications
    void getNotifications(JsonCallback callback);
    void markNotificationsRead(JsonCallback callback);

    // WebSocket ticket: short-lived, single-use, authenticated by the bearer token.
    // Telemetry is sent as the Sec-WebSocket-Protocol value, never in the URL.
    void createWsTicket(JsonCallback callback);

signals:
    void networkError(const QString& error);
    void sslErrors(const QList<QSslError>& errors);
    // Emitted when a failed request moved the client to another server.
    void originChanged(const QString& origin);

private slots:
    void onFinished(QNetworkReply* reply);
    void onSslErrors(QNetworkReply* reply, const QList<QSslError>& errors);

private:
    struct PendingRequest {
        JsonCallback callback;
        QString method;
        QString endpoint;
        QJsonObject data;
        QMap<QByteArray, QByteArray> extraHeaders;
        QString origin;
        int attempt = 0;
        bool retryable = false;
    };

    void sendRequest(const QString& method, const QString& endpoint, const QJsonObject& data, JsonCallback callback,
                     const QMap<QByteArray, QByteArray>& extraHeaders = {});
    void sendRequestAt(const QString& method, const QString& endpoint, const QJsonObject& data,
                       JsonCallback callback, const QString& origin, int attempt,
                       const QMap<QByteArray, QByteArray>& extraHeaders = {});
    void sendMultipartRequest(const QString& endpoint, const QHttpMultiPart* multiPart, JsonCallback callback);
    QNetworkRequest createRequest(const QString& endpoint, const QString& origin = QString());
    void handleResponse(QNetworkReply* reply, JsonCallback callback);
    QString nextOrigin(const QString& origin) const;
    void activateOrigin(const QString& origin);

    QNetworkAccessManager m_nam;
    QUrl m_baseUrl;
    QString m_origin;
    QStringList m_origins;
    QString m_accessToken;
    QString m_refreshToken;
    QString m_deviceName;
    QMap<QNetworkReply*, PendingRequest> m_pendingRequests;
};

#endif // APICLIENT_H