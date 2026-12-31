#ifndef WEBSOCKETCLIENT_H
#define WEBSOCKETCLIENT_H

#include <QObject>
#include <QWebSocket>
#include <QTimer>
#include <QUrl>
#include <QSslConfiguration>
#include <QJsonObject>
#include <QJsonDocument>
#include <QMap>
#include <functional>
#include "MessageProtocol.h"

class WebSocketClient : public QObject
{
    Q_OBJECT

public:
    explicit WebSocketClient(QObject *parent = nullptr);
    ~WebSocketClient() override;

    // Authenticate with a short-lived single-use ticket sent as the
    // chatapp.v1.<ticket> WebSocket subprotocol (never a URL query/JWT).
    // resetBackoff=false is used for automatic reconnects that already
    // consumed one reconnect attempt.
    void connectToServer(const QUrl& url, const QString& ticket, bool resetBackoff = true);
    void scheduleReconnect();
    void disconnect();
    bool isConnected() const { return m_connected; }
    
    // Send message
    void sendMessage(const Protocol::BaseMessage& message);
    void sendMessage(const QJsonObject& payload, Protocol::MessageType type);
    
    // Request-response pattern
    using ResponseCallback = std::function<void(const Protocol::BaseMessage&)>;
    void sendRequest(const Protocol::BaseMessage& request, ResponseCallback callback, int timeoutMs = 10000);
    
    // Subscribe to message types
    using MessageHandler = std::function<void(const Protocol::BaseMessage&)>;
    void subscribe(Protocol::MessageType type, MessageHandler handler);
    void unsubscribe(Protocol::MessageType type);

signals:
    void connected();
    void disconnected(const QString& reason);
    void errorOccurred(const QString& error);
    void messageReceived(const Protocol::BaseMessage& message);
    void connectionStateChanged(bool connected);
    // Emitted after the backoff timer expires; the owner must request a fresh
    // single-use ticket and call connectToServer again.
    void reconnectRequested();
    
    // Specific events
    void authResponseReceived(const Protocol::AuthResponse& response);
    void serverListReceived(const QList<Protocol::ServerInfo>& servers);
    void serverCreated(const Protocol::ServerInfo& server);
    void serverUpdated(const Protocol::ServerInfo& server);
    void serverDeleted(const QString& serverId);
    void serverMemberJoined(const QString& serverId, const Protocol::UserInfo& user);
    void serverMemberLeft(const QString& serverId, const QString& userId);
    void channelListReceived(const QString& serverId, const QList<Protocol::ChannelInfo>& channels);
    void channelCreated(const Protocol::ChannelInfo& channel);
    void channelUpdated(const Protocol::ChannelInfo& channel);
    void channelDeleted(const QString& channelId);
    void messageReceived(const Protocol::MessageInfo& message);
    void messageUpdated(const Protocol::MessageInfo& message);
    void messageDeleted(const QString& messageId, const QString& channelId);
    void reactionAdded(const QString& messageId, const Protocol::ReactionInfo& reaction);
    void reactionRemoved(const QString& messageId, const QString& emoji, const QString& userId, const Protocol::ReactionInfo& reaction);
    void typingStarted(const QString& channelId, const QString& userId, const QString& username);
    void typingStopped(const QString& channelId, const QString& userId);
    void dmListReceived(const QList<Protocol::DMInfo>& dms);
    void dmCreated(const Protocol::DMInfo& dm);
    void dmReadReceived(const QString& dmId, const QString& userId, const QString& readAt);
    void userPresenceUpdated(const Protocol::UserInfo& user);
    void notificationReceived(const QString& title, const QString& body, const QJsonObject& data);

private slots:
    void onConnected();
    void onDisconnected();
    void onError(QAbstractSocket::SocketError error);
    void onTextMessageReceived(const QString& message);
    void onBinaryMessageReceived(const QByteArray& message);
    void onSslErrors(const QList<QSslError>& errors);
    void onHeartbeatTimeout();
    void onRequestTimeout(const QString& requestId);
    void sendHeartbeat();

private:
    void processMessage(const Protocol::BaseMessage& message);
    void handleResponse(const Protocol::BaseMessage& message);
    void handleEvent(const Protocol::BaseMessage& message);
    void parseAuthResponse(const QJsonObject& payload);
    void parseServerList(const QJsonObject& payload);
    void parseServerInfo(const QJsonObject& payload);
    void parseChannelList(const QJsonObject& payload);
    void parseChannelInfo(const QJsonObject& payload);
    Protocol::MessageInfo parseMessageInfo(const QJsonObject& payload);
    Protocol::ReactionInfo parseReactionInfo(const QJsonObject& payload);
    Protocol::UserInfo parseUserInfo(const QJsonObject& payload);
    Protocol::DMInfo parseDMInfo(const QJsonObject& payload);
    void parseError(const QJsonObject& payload);
    void parseTypingEvent(const QJsonObject& payload);
    void parseNotification(const QJsonObject& payload);
    
    void reconnect();

    QWebSocket m_socket;
    QUrl m_serverUrl;
    QTimer m_heartbeatTimer;
    QTimer m_reconnectTimer;
    QMap<QString, std::pair<ResponseCallback, QTimer*>> m_pendingRequests;
    QMap<Protocol::MessageType, QList<MessageHandler>> m_subscriptions;
    bool m_connected = false;
    bool m_authenticated = false;
    QString m_accessToken;
    int m_reconnectAttempts = 0;
    static constexpr int MAX_RECONNECT_ATTEMPTS = 10;
    static constexpr int HEARTBEAT_INTERVAL = 30000;  // 30 seconds
    static constexpr int RECONNECT_BASE_DELAY = 1000;  // 1 second
};

#endif // WEBSOCKETCLIENT_H