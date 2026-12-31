#include "WebSocketClient.h"
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <QNetworkRequest>
#include <QSslConfiguration>
#include <QDebug>
#include <QRandomGenerator>

WebSocketClient::WebSocketClient(QObject *parent)
    : QObject(parent)
{
    connect(&m_socket, &QWebSocket::connected, this, &WebSocketClient::onConnected);
    connect(&m_socket, &QWebSocket::disconnected, this, &WebSocketClient::onDisconnected);
    connect(&m_socket, QOverload<QAbstractSocket::SocketError>::of(&QWebSocket::errorOccurred), 
            this, &WebSocketClient::onError);
    connect(&m_socket, &QWebSocket::textMessageReceived, this, &WebSocketClient::onTextMessageReceived);
    connect(&m_socket, &QWebSocket::binaryMessageReceived, this, &WebSocketClient::onBinaryMessageReceived);
    connect(&m_socket, &QWebSocket::sslErrors, this, &WebSocketClient::onSslErrors);

    // Heartbeat timer
    connect(&m_heartbeatTimer, &QTimer::timeout, this, &WebSocketClient::sendHeartbeat);
    m_heartbeatTimer.setInterval(HEARTBEAT_INTERVAL);

    // Reconnect timer: ask the owner for a fresh single-use ticket instead of
    // reusing a consumed ticket or putting a bearer JWT in the URL.
    m_reconnectTimer.setSingleShot(true);
    connect(&m_reconnectTimer, &QTimer::timeout, this, &WebSocketClient::reconnectRequested);
}

WebSocketClient::~WebSocketClient()
{
    disconnect();
}

void WebSocketClient::connectToServer(const QUrl& url, const QString& ticket, bool resetBackoff)
{
    if (ticket.isEmpty()) {
        emit errorOccurred("Missing WebSocket authentication ticket");
        return;
    }
    m_serverUrl = url;
    if (resetBackoff) m_reconnectAttempts = 0;
    m_reconnectTimer.stop();
    
    // Configure SSL for WSS. Certificate and hostname verification stay on.
    if (url.scheme() == "wss") {
        QSslConfiguration sslConfig = QSslConfiguration::defaultConfiguration();
        sslConfig.setPeerVerifyMode(QSslSocket::VerifyPeer);
        m_socket.setSslConfiguration(sslConfig);
    }

    qDebug() << "Connecting to:" << url.toString();
    // Send the handshake through a request so we can attach headers
    // (ngrok skip-warning; harmless on other servers). The one-time ticket is
    // carried in Sec-WebSocket-Protocol, never in the request URL.
    QNetworkRequest wsRequest(url);
    wsRequest.setRawHeader("User-Agent", "ChatAppClient/1.0");
    wsRequest.setRawHeader("ngrok-skip-browser-warning", "true");
    wsRequest.setRawHeader("Sec-WebSocket-Protocol",
                           QByteArray("chatapp.v1.") + ticket.toUtf8());
    m_socket.open(wsRequest);
}

void WebSocketClient::scheduleReconnect()
{
    if (!m_reconnectTimer.isActive()) reconnect();
}

void WebSocketClient::disconnect()
{
    m_heartbeatTimer.stop();
    m_reconnectTimer.stop();
    
    // Clean up pending requests
    for (auto it = m_pendingRequests.begin(); it != m_pendingRequests.end(); ++it) {
        it.value().second->stop();
        it.value().second->deleteLater();
    }
    m_pendingRequests.clear();

    if (m_socket.state() == QAbstractSocket::ConnectedState || 
        m_socket.state() == QAbstractSocket::ConnectingState) {
        m_socket.close(QWebSocketProtocol::CloseCodeNormal, "Client disconnect");
    }
    m_connected = false;
    m_authenticated = false;
}

void WebSocketClient::sendMessage(const Protocol::BaseMessage& message)
{
    if (!m_connected) {
        qWarning() << "Cannot send message: not connected";
        return;
    }
    m_socket.sendBinaryMessage(message.toBinary());
}

void WebSocketClient::sendMessage(const QJsonObject& payload, Protocol::MessageType type)
{
    Protocol::BaseMessage msg(type);
    msg.payload = payload;
    sendMessage(msg);
}

void WebSocketClient::sendRequest(const Protocol::BaseMessage& request, ResponseCallback callback, int timeoutMs)
{
    if (!m_connected) {
        qWarning() << "Cannot send request: not connected";
        Protocol::BaseMessage errorResp(Protocol::MessageType::Error);
        errorResp.payload["code"] = "NOT_CONNECTED";
        errorResp.payload["message"] = "WebSocket not connected";
        callback(errorResp);
        return;
    }

    QString requestId = request.requestId;
    
    // Create timeout timer
    QTimer* timeoutTimer = new QTimer(this);
    timeoutTimer->setSingleShot(true);
    timeoutTimer->setInterval(timeoutMs);
    
    m_pendingRequests[requestId] = {callback, timeoutTimer};
    
    connect(timeoutTimer, &QTimer::timeout, this, [this, requestId]() {
        onRequestTimeout(requestId);
    });
    
    sendMessage(request);
}

void WebSocketClient::subscribe(Protocol::MessageType type, MessageHandler handler)
{
    m_subscriptions[type].append(handler);
}

void WebSocketClient::unsubscribe(Protocol::MessageType type)
{
    m_subscriptions.remove(type);
}

void WebSocketClient::onConnected()
{
    qDebug() << "WebSocket connected";
    m_connected = true;
    m_reconnectAttempts = 0;
    m_heartbeatTimer.start();
    emit connected();
    emit connectionStateChanged(true);
}

void WebSocketClient::onDisconnected()
{
    qDebug() << "WebSocket disconnected";
    m_heartbeatTimer.stop();
    bool wasConnected = m_connected;
    m_connected = false;
    m_authenticated = false;
    
    QString reason = m_socket.closeReason().isEmpty() ? "Connection closed" : m_socket.closeReason();
    emit disconnected(reason);
    emit connectionStateChanged(false);
    
    if (wasConnected) scheduleReconnect();
}

void WebSocketClient::onError(QAbstractSocket::SocketError error)
{
    QString errorStr = m_socket.errorString();
    qWarning() << "WebSocket error:" << error << errorStr;
    emit errorOccurred(errorStr);
    // Failed initial handshakes (expired ticket, restart, temporary network
    // failure) do not always emit disconnected(), so schedule a fresh-ticket
    // retry with the same bounded backoff here.
    if (!m_connected) scheduleReconnect();
}

void WebSocketClient::onTextMessageReceived(const QString& message)
{
    QByteArray data = message.toUtf8();
    Protocol::BaseMessage msg = Protocol::BaseMessage::fromBinary(data);
    if (msg.type != Protocol::MessageType::Error) {
        processMessage(msg);
    }
}

void WebSocketClient::onBinaryMessageReceived(const QByteArray& message)
{
    Protocol::BaseMessage msg = Protocol::BaseMessage::fromBinary(message);
    if (msg.type != Protocol::MessageType::Error) {
        processMessage(msg);
    }
}

void WebSocketClient::onSslErrors(const QList<QSslError>& errors)
{
    for (const QSslError& error : errors) {
        qWarning() << "TLS certificate verification failed:" << error.errorString();
    }
    // Never ignore TLS errors: the socket must close rather than expose the
    // one-time ticket/session traffic to an unverified server.
    emit errorOccurred("TLS certificate verification failed");
}

void WebSocketClient::onHeartbeatTimeout()
{
    qWarning() << "Heartbeat timeout, reconnecting...";
    disconnect();
    reconnect();
}

void WebSocketClient::onRequestTimeout(const QString& requestId)
{
    auto it = m_pendingRequests.find(requestId);
    if (it != m_pendingRequests.end()) {
        Protocol::BaseMessage errorResp(Protocol::MessageType::Error);
        errorResp.payload["code"] = "TIMEOUT";
        errorResp.payload["message"] = "Request timed out";
        errorResp.requestId = requestId;
        it->first(errorResp);
        it->second->deleteLater();
        m_pendingRequests.erase(it);
    }
}

void WebSocketClient::sendHeartbeat()
{
    if (m_connected) {
        sendMessage(Protocol::Messages::makeHeartbeat());
    }
}

void WebSocketClient::processMessage(const Protocol::BaseMessage& message)
{
    // Handle request responses
    if (!message.requestId.isEmpty() && m_pendingRequests.contains(message.requestId)) {
        handleResponse(message);
        return;
    }
    
    // Handle events/broadcasts
    handleEvent(message);
}

void WebSocketClient::handleResponse(const Protocol::BaseMessage& message)
{
    auto it = m_pendingRequests.find(message.requestId);
    if (it != m_pendingRequests.end()) {
        it->second->stop();
        it->second->deleteLater();
        it->first(message);
        m_pendingRequests.erase(it);
    }
}

void WebSocketClient::handleEvent(const Protocol::BaseMessage& message)
{
    emit messageReceived(message);
    
    // Call subscribers
    if (m_subscriptions.contains(message.type)) {
        for (const auto& handler : m_subscriptions[message.type]) {
            handler(message);
        }
    }
    
    // Parse specific event types
    switch (message.type) {
        case Protocol::MessageType::AuthResponse:
            parseAuthResponse(message.payload);
            break;
        case Protocol::MessageType::ServerList:
            parseServerList(message.payload);
            break;
        case Protocol::MessageType::ServerCreate:
        case Protocol::MessageType::ServerUpdate:
            parseServerInfo(message.payload);
            break;
        case Protocol::MessageType::ServerDelete: {
            QString serverId = message.payload["server_id"].toString();
            emit serverDeleted(serverId);
            break;
        }
        case Protocol::MessageType::ServerMemberAdd:
        case Protocol::MessageType::ServerMemberUpdate: {
            QString serverId = message.payload["server_id"].toString();
            Protocol::UserInfo user = parseUserInfo(message.payload["user"].toObject());
            emit serverMemberJoined(serverId, user);
            break;
        }
        case Protocol::MessageType::ServerMemberRemove: {
            QString serverId = message.payload["server_id"].toString();
            QString userId = message.payload["user_id"].toString();
            emit serverMemberLeft(serverId, userId);
            break;
        }
        case Protocol::MessageType::ChannelList:
            parseChannelList(message.payload);
            break;
        case Protocol::MessageType::ChannelCreate:
        case Protocol::MessageType::ChannelUpdate:
            parseChannelInfo(message.payload);
            break;
        case Protocol::MessageType::ChannelDelete: {
            QString channelId = message.payload["channel_id"].toString();
            emit channelDeleted(channelId);
            break;
        }
        case Protocol::MessageType::MessageNew:
        case Protocol::MessageType::MessageUpdate: {
            Protocol::MessageInfo msgInfo = parseMessageInfo(message.payload);
            if (message.type == Protocol::MessageType::MessageNew) {
                emit messageReceived(msgInfo);
            } else {
                emit messageUpdated(msgInfo);
            }
            break;
        }
        case Protocol::MessageType::MessageDelete: {
            QString messageId = message.payload["message_id"].toString();
            QString channelId = message.payload["channel_id"].toString();
            emit messageDeleted(messageId, channelId);
            break;
        }
        case Protocol::MessageType::MessageReactionAdd: {
            QString messageId = message.payload["message_id"].toString();
            Protocol::ReactionInfo reaction = parseReactionInfo(message.payload["reaction"].toObject());
            emit reactionAdded(messageId, reaction);
            break;
        }
        case Protocol::MessageType::MessageReactionRemove: {
            QString messageId = message.payload["message_id"].toString();
            QString emoji = message.payload["emoji"].toString();
            QString userId = message.payload["user_id"].toString();
            Protocol::ReactionInfo reaction = parseReactionInfo(message.payload["reaction"].toObject());
            emit reactionRemoved(messageId, emoji, userId, reaction);
            break;
        }
        case Protocol::MessageType::ChannelTypingStart:
        case Protocol::MessageType::DMTypingStart:
            parseTypingEvent(message.payload);
            break;
        case Protocol::MessageType::ChannelTypingStop:
        case Protocol::MessageType::DMTypingStop: {
            QString channelId = message.payload["channel_id"].toString();
            QString userId = message.payload["user_id"].toString();
            emit typingStopped(channelId, userId);
            break;
        }
        case Protocol::MessageType::DMList:
            parseDMInfo(message.payload);
            break;
        case Protocol::MessageType::DMCreate: {
            Protocol::DMInfo dm = parseDMInfo(message.payload);
            emit dmCreated(dm);
            break;
        }
        case Protocol::MessageType::DMRead: {
            // "Seen" receipt from the other participant of a DM.
            emit dmReadReceived(message.payload["dm_id"].toString(),
                                message.payload["user_id"].toString(),
                                message.payload["read_at"].toString());
            break;
        }
        case Protocol::MessageType::UserPresence: {
            Protocol::UserInfo user = parseUserInfo(message.payload["user"].toObject());
            emit userPresenceUpdated(user);
            break;
        }
        case Protocol::MessageType::Notification:
            parseNotification(message.payload);
            break;
        case Protocol::MessageType::Error:
            parseError(message.payload);
            break;
        default:
            break;
    }
}

void WebSocketClient::reconnect()
{
    if (m_reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
        qCritical() << "Max reconnect attempts reached";
        emit errorOccurred("Max reconnect attempts reached. Please restart the application.");
        return;
    }
    
    m_reconnectAttempts++;
    int delay = qMin(RECONNECT_BASE_DELAY * (1 << (m_reconnectAttempts - 1)), 30000);
    // Add jitter
    delay += QRandomGenerator::global()->bounded(0, 1000);
    
    qDebug() << "Reconnecting in" << delay << "ms (attempt" << m_reconnectAttempts << ")";
    m_reconnectTimer.start(delay);
}

// Parsing functions
void WebSocketClient::parseAuthResponse(const QJsonObject& payload)
{
    Protocol::AuthResponse resp = Protocol::AuthResponse::fromPayload(payload);
    if (resp.success) {
        m_accessToken = resp.accessToken;
        m_authenticated = true;
    }
    emit authResponseReceived(resp);
}

void WebSocketClient::parseServerList(const QJsonObject& payload)
{
    QList<Protocol::ServerInfo> servers;
    QJsonArray arr = payload["servers"].toArray();
    for (const QJsonValue& val : arr) {
        QJsonObject obj = val.toObject();
        Protocol::ServerInfo server;
        server.id = obj["id"].toString();
        server.name = obj["name"].toString();
        server.description = obj["description"].toString();
        server.iconUrl = obj["icon_url"].toString();
        server.ownerId = obj["owner_id"].toString();
        server.isMember = obj["is_member"].toBool();
        server.memberCount = obj["member_count"].toInt();
        server.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        
        QJsonArray memberIds = obj["member_ids"].toArray();
        for (const QJsonValue& mid : memberIds) {
            server.memberIds.append(mid.toString());
        }
        servers.append(server);
    }
    emit serverListReceived(servers);
}

void WebSocketClient::parseServerInfo(const QJsonObject& payload)
{
    Protocol::ServerInfo server;
    server.id = payload["id"].toString();
    server.name = payload["name"].toString();
    server.description = payload["description"].toString();
    server.iconUrl = payload["icon_url"].toString();
    server.ownerId = payload["owner_id"].toString();
    server.isMember = payload["is_member"].toBool();
    server.memberCount = payload["member_count"].toInt();
    server.createdAt = QDateTime::fromString(payload["created_at"].toString(), Qt::ISODateWithMs);
    emit serverCreated(server);
}

void WebSocketClient::parseChannelList(const QJsonObject& payload)
{
    QString serverId = payload["server_id"].toString();
    QList<Protocol::ChannelInfo> channels;
    
    QJsonArray arr = payload["channels"].toArray();
    for (const QJsonValue& val : arr) {
        QJsonObject obj = val.toObject();
        Protocol::ChannelInfo channel;
        channel.id = obj["id"].toString();
        channel.serverId = obj["server_id"].toString();
        channel.name = obj["name"].toString();
        channel.topic = obj["topic"].toString();
        channel.type = obj["type"].toInt();
        channel.position = obj["position"].toInt();
        channel.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        channel.isJoined = obj["is_joined"].toBool();
        channel.unreadCount = obj["unread_count"].toInt();
        channel.lastMessageId = obj["last_message_id"].toString();
        channels.append(channel);
    }
    emit channelListReceived(serverId, channels);
}

void WebSocketClient::parseChannelInfo(const QJsonObject& payload)
{
    Protocol::ChannelInfo channel;
    channel.id = payload["id"].toString();
    channel.serverId = payload["server_id"].toString();
    channel.name = payload["name"].toString();
    channel.topic = payload["topic"].toString();
    channel.type = payload["type"].toInt();
    channel.position = payload["position"].toInt();
    channel.createdAt = QDateTime::fromString(payload["created_at"].toString(), Qt::ISODateWithMs);
    channel.isJoined = payload["is_joined"].toBool();
    channel.unreadCount = payload["unread_count"].toInt();
    channel.lastMessageId = payload["last_message_id"].toString();
    emit channelCreated(channel);
}

Protocol::MessageInfo WebSocketClient::parseMessageInfo(const QJsonObject& obj)
{
    Protocol::MessageInfo msg;
    msg.id = obj["id"].toString();
    msg.channelId = obj["channel_id"].toString();
    msg.dmId = obj["dm_id"].toString();
    msg.authorId = obj["author_id"].toString();
    msg.authorName = obj["author_name"].toString();
    msg.authorAvatar = obj["author_avatar"].toString();
    msg.content = obj["content"].toString();
    msg.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
    
    if (obj.contains("updated_at") && !obj["updated_at"].isNull()) {
        msg.updatedAt = QDateTime::fromString(obj["updated_at"].toString(), Qt::ISODateWithMs);
    }
    if (obj.contains("edited_at") && !obj["edited_at"].isNull()) {
        msg.editedAt = obj["edited_at"].toString();
    }
    msg.replyToId = obj["reply_to_id"].toString();
    msg.replyToAuthor = obj["reply_to_author"].toString();
    msg.replyToContent = obj["reply_to_content"].toString();
    
    QJsonArray mentions = obj["mentions"].toArray();
    for (const QJsonValue& m : mentions) msg.mentions.append(m.toString());
    
    QJsonArray reactions = obj["reactions"].toArray();
    for (const QJsonValue& r : reactions) {
        msg.reactions.append(parseReactionInfo(r.toObject()));
    }
    
    msg.isPinned = obj["is_pinned"].toBool();
    msg.isOwn = obj["is_own"].toBool();
    
    QJsonArray attachments = obj["attachments"].toArray();
    for (const QJsonValue& a : attachments) {
        if (a.isObject()) msg.attachmentData.append(a.toObject());
        else if (a.isString()) msg.attachments.append(a.toString());
    }
    
    QJsonArray embeds = obj["embeds"].toArray();
    for (const QJsonValue& e : embeds) msg.embeds.append(e.toString());
    
    return msg;
}

Protocol::ReactionInfo WebSocketClient::parseReactionInfo(const QJsonObject& obj)
{
    Protocol::ReactionInfo reaction;
    reaction.emoji = obj["emoji"].toString();
    reaction.count = obj["count"].toInt();
    reaction.me = obj["me"].toBool();
    
    QJsonArray users = obj["user_ids"].toArray();
    for (const QJsonValue& u : users) reaction.userIds.append(u.toString());
    
    return reaction;
}

Protocol::UserInfo WebSocketClient::parseUserInfo(const QJsonObject& obj)
{
    Protocol::UserInfo user;
    user.id = obj["id"].toString();
    user.username = obj["username"].toString();
    user.email = obj["email"].toString();
    user.avatarUrl = obj["avatar_url"].toString();
    user.status = obj["status"].toString();
    user.customStatus = obj["custom_status"].toString();
    user.lastSeen = QDateTime::fromString(obj["last_seen"].toString(), Qt::ISODateWithMs);
    user.isBot = obj["is_bot"].toBool();
    user.isBlocked = obj["is_blocked"].toBool();
    user.isFriend = obj["is_friend"].toBool();
    
    QJsonArray mutual = obj["mutual_servers"].toArray();
    for (const QJsonValue& m : mutual) user.mutualServers.append(m.toString());
    
    return user;
}

Protocol::DMInfo WebSocketClient::parseDMInfo(const QJsonObject& payload)
{
    Protocol::DMInfo dm;
    dm.id = payload["id"].toString();
    
    QJsonArray participants = payload["participants"].toArray();
    for (const QJsonValue& p : participants) {
        dm.participantIds.append(p["id"].toString());
        dm.participants.append(parseUserInfo(p.toObject()));
    }
    
    dm.lastMessageId = payload["last_message_id"].toString();
    dm.lastMessageAt = QDateTime::fromString(payload["last_message_at"].toString(), Qt::ISODateWithMs);
    dm.unreadCount = payload["unread_count"].toInt();
    
    emit dmListReceived({dm});
    return dm;
}

void WebSocketClient::parseTypingEvent(const QJsonObject& payload)
{
    QString channelId = payload["channel_id"].toString();
    QString userId = payload["user_id"].toString();
    QString username = payload["username"].toString();
    emit typingStarted(channelId, userId, username);
}

void WebSocketClient::parseNotification(const QJsonObject& payload)
{
    QString title = payload["title"].toString();
    QString body = payload["body"].toString();
    // The server sends the useful fields (kind, from_username, channel_id,
    // dm_id, message_id, ...) flat in the payload — hand the whole object over.
    emit notificationReceived(title, body, payload);
}

void WebSocketClient::parseError(const QJsonObject& payload)
{
    QString code = payload["code"].toString();
    QString message = payload["message"].toString();
    emit errorOccurred(QString("[%1] %2").arg(code, message));
}