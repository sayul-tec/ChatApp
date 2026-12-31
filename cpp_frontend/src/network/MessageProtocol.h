#ifndef MESSAGEPROTOCOL_H
#define MESSAGEPROTOCOL_H

#include <QObject>
#include <QJsonObject>
#include <QJsonArray>
#include <QJsonDocument>
#include <QVariant>
#include <QString>
#include <QStringList>
#include <QList>
#include <QDateTime>
#include <QUuid>

namespace Protocol {

// Message types for WebSocket communication
enum class MessageType : int {
    // Connection
    Connect = 100,
    ConnectAck = 101,
    Disconnect = 102,
    Heartbeat = 103,
    HeartbeatAck = 104,
    
    // Authentication
    AuthLogin = 200,
    AuthRegister = 201,
    AuthResponse = 202,
    AuthRefresh = 203,
    AuthLogout = 204,
    
    // Servers
    ServerList = 300,
    ServerCreate = 301,
    ServerUpdate = 302,
    ServerDelete = 303,
    ServerJoin = 304,
    ServerLeave = 305,
    ServerMemberList = 306,
    ServerMemberAdd = 307,
    ServerMemberRemove = 308,
    ServerMemberUpdate = 309,
    ServerInviteCreate = 310,
    ServerInviteJoin = 311,
    
    // Channels
    ChannelList = 400,
    ChannelCreate = 401,
    ChannelUpdate = 402,
    ChannelDelete = 403,
    ChannelJoin = 404,
    ChannelLeave = 405,
    ChannelMessages = 406,
    ChannelMessageSend = 407,
    ChannelMessageUpdate = 408,
    ChannelMessageDelete = 409,
    ChannelTypingStart = 410,
    ChannelTypingStop = 411,
    ChannelPinnedMessages = 412,
    ChannelPinMessage = 413,
    ChannelUnpinMessage = 414,
    
    // Messages
    MessageNew = 500,
    MessageUpdate = 501,
    MessageDelete = 502,
    MessageReply = 503,
    MessageEdit = 504,
    MessageReactionAdd = 505,
    MessageReactionRemove = 506,
    MessageReactions = 507,
    MessageRead = 508,
    MessageSearch = 509,
    
    // Direct Messages
    DMList = 600,
    DMCreate = 601,
    DMClose = 602,
    DMMessages = 603,
    DMSend = 604,
    DMTypingStart = 605,
    DMTypingStop = 606,
    DMRead = 607,
    
    // Users
    UserProfile = 700,
    UserUpdate = 701,
    UserSearch = 702,
    UserPresence = 703,
    UserSettings = 704,
    UserBlock = 705,
    UserUnblock = 706,
    UserFriendRequest = 707,
    UserFriendAccept = 708,
    UserFriendReject = 709,
    UserFriendList = 710,
    
    // Reactions
    ReactionList = 800,
    ReactionAdd = 801,
    ReactionRemove = 802,
    
    // Notifications
    Notification = 900,
    NotificationAck = 901,
    
    // Errors
    Error = 999
};

// Base message structure
struct BaseMessage {
    MessageType type;
    QString requestId;  // For request-response correlation
    QDateTime timestamp;
    QJsonObject payload;
    
    BaseMessage(MessageType t = MessageType::Error) : type(t), requestId(QUuid::createUuid().toString(QUuid::WithoutBraces)), timestamp(QDateTime::currentDateTimeUtc()) {}
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["type"] = static_cast<int>(type);
        obj["request_id"] = requestId;
        obj["timestamp"] = timestamp.toString(Qt::ISODateWithMs);
        obj["payload"] = payload;
        return obj;
    }
    
    QByteArray toBinary() const {
        return QJsonDocument(toJson()).toJson(QJsonDocument::Compact);
    }
    
    static BaseMessage fromJson(const QJsonObject& obj) {
        BaseMessage msg;
        msg.type = static_cast<MessageType>(obj["type"].toInt());
        msg.requestId = obj["request_id"].toString();
        msg.timestamp = QDateTime::fromString(obj["timestamp"].toString(), Qt::ISODateWithMs);
        msg.payload = obj["payload"].toObject();
        return msg;
    }
    
    static BaseMessage fromBinary(const QByteArray& data) {
        QJsonParseError error;
        QJsonDocument doc = QJsonDocument::fromJson(data, &error);
        if (error.error != QJsonParseError::NoError || !doc.isObject()) {
            return BaseMessage(MessageType::Error);
        }
        return fromJson(doc.object());
    }
};

// Helper functions for creating specific messages
namespace Messages {

inline BaseMessage makeAuthLogin(const QString& username, const QString& password) {
    BaseMessage msg(MessageType::AuthLogin);
    msg.payload["username"] = username;
    msg.payload["password"] = password;
    return msg;
}

inline BaseMessage makeAuthRegister(const QString& username, const QString& email, const QString& password) {
    BaseMessage msg(MessageType::AuthRegister);
    msg.payload["username"] = username;
    msg.payload["email"] = email;
    msg.payload["password"] = password;
    return msg;
}

inline BaseMessage makeAuthRefresh(const QString& refreshToken) {
    BaseMessage msg(MessageType::AuthRefresh);
    msg.payload["refresh_token"] = refreshToken;
    return msg;
}

inline BaseMessage makeHeartbeat() {
    return BaseMessage(MessageType::Heartbeat);
}

inline BaseMessage makeServerCreate(const QString& name, const QString& description, const QString& icon) {
    BaseMessage msg(MessageType::ServerCreate);
    msg.payload["name"] = name;
    msg.payload["description"] = description;
    msg.payload["icon"] = icon;
    return msg;
}

inline BaseMessage makeServerJoin(const QString& inviteCode) {
    BaseMessage msg(MessageType::ServerJoin);
    msg.payload["invite_code"] = inviteCode;
    return msg;
}

inline BaseMessage makeChannelCreate(const QString& serverId, const QString& name, int type, const QString& topic) {
    BaseMessage msg(MessageType::ChannelCreate);
    msg.payload["server_id"] = serverId;
    msg.payload["name"] = name;
    msg.payload["type"] = type;  // 0=text, 1=voice, 2=announcement
    msg.payload["topic"] = topic;
    return msg;
}

inline BaseMessage makeChannelJoin(const QString& channelId) {
    BaseMessage msg(MessageType::ChannelJoin);
    msg.payload["channel_id"] = channelId;
    return msg;
}

inline BaseMessage makeChannelLeave(const QString& channelId) {
    BaseMessage msg(MessageType::ChannelLeave);
    msg.payload["channel_id"] = channelId;
    return msg;
}

inline BaseMessage makeMessageSend(const QString& channelId, const QString& content, const QString& replyToId = "", const QStringList& mentions = {}, const QJsonObject& attachment = {}) {
    BaseMessage msg(MessageType::ChannelMessageSend);
    msg.payload["channel_id"] = channelId;
    msg.payload["content"] = content;
    msg.payload["reply_to"] = replyToId;
    QJsonArray mentionsArray;
    for (const QString& m : mentions) mentionsArray.append(m);
    msg.payload["mentions"] = mentionsArray;
    if (!attachment.isEmpty()) msg.payload["attachment"] = attachment;
    return msg;
}

inline BaseMessage makeMessageEdit(const QString& messageId, const QString& newContent) {
    BaseMessage msg(MessageType::ChannelMessageUpdate);
    msg.payload["message_id"] = messageId;
    msg.payload["content"] = newContent;
    return msg;
}

inline BaseMessage makeMessageDelete(const QString& messageId) {
    BaseMessage msg(MessageType::ChannelMessageDelete);
    msg.payload["message_id"] = messageId;
    return msg;
}

inline BaseMessage makeMessageReactionAdd(const QString& messageId, const QString& emoji) {
    BaseMessage msg(MessageType::MessageReactionAdd);
    msg.payload["message_id"] = messageId;
    msg.payload["emoji"] = emoji;
    return msg;
}

inline BaseMessage makeMessageReactionRemove(const QString& messageId, const QString& emoji) {
    BaseMessage msg(MessageType::MessageReactionRemove);
    msg.payload["message_id"] = messageId;
    msg.payload["emoji"] = emoji;
    return msg;
}

inline BaseMessage makeDmCreate(const QString& userId) {
    BaseMessage msg(MessageType::DMCreate);
    msg.payload["user_id"] = userId;
    return msg;
}

inline BaseMessage makeDmSend(const QString& dmId, const QString& content, const QString& replyToId = "", const QJsonObject& attachment = {}) {
    BaseMessage msg(MessageType::DMSend);
    msg.payload["dm_id"] = dmId;
    msg.payload["content"] = content;
    msg.payload["reply_to"] = replyToId;
    if (!attachment.isEmpty()) msg.payload["attachment"] = attachment;
    return msg;
}

inline BaseMessage makeTypingStart(const QString& channelId) {
    BaseMessage msg(MessageType::ChannelTypingStart);
    msg.payload["channel_id"] = channelId;
    return msg;
}

inline BaseMessage makeTypingStop(const QString& channelId) {
    BaseMessage msg(MessageType::ChannelTypingStop);
    msg.payload["channel_id"] = channelId;
    return msg;
}

inline BaseMessage makeMessageSearch(const QString& channelId, const QString& query, int limit = 50) {
    BaseMessage msg(MessageType::MessageSearch);
    msg.payload["channel_id"] = channelId;
    msg.payload["query"] = query;
    msg.payload["limit"] = limit;
    return msg;
}

inline BaseMessage makeUserSearch(const QString& query) {
    BaseMessage msg(MessageType::UserSearch);
    msg.payload["query"] = query;
    return msg;
}

inline BaseMessage makeUserPresenceUpdate(const QString& status, const QString& customStatus = "") {
    BaseMessage msg(MessageType::UserPresence);
    msg.payload["status"] = status;  // online, idle, dnd, invisible
    msg.payload["custom_status"] = customStatus;
    return msg;
}

inline BaseMessage makeError(const QString& code, const QString& message) {
    BaseMessage msg(MessageType::Error);
    msg.payload["code"] = code;
    msg.payload["message"] = message;
    return msg;
}

} // namespace Messages

// Payload structures for parsing responses
struct AuthResponse {
    bool success = false;
    QString accessToken;
    QString refreshToken;
    QString userId;
    QString username;
    QString email;
    QString avatarUrl;
    QString error;
    
    static AuthResponse fromPayload(const QJsonObject& payload) {
        AuthResponse resp;
        resp.success = payload["success"].toBool();
        resp.accessToken = payload["access_token"].toString();
        resp.refreshToken = payload["refresh_token"].toString();
        resp.userId = payload["user_id"].toString();
        resp.username = payload["username"].toString();
        resp.email = payload["email"].toString();
        resp.avatarUrl = payload["avatar_url"].toString();
        resp.error = payload["error"].toString();
        return resp;
    }
};

struct ServerInfo {
    QString id;
    QString name;
    QString description;
    QString iconUrl;
    QString ownerId;
    bool isMember = false;
    QStringList memberIds;
    QDateTime createdAt;
    int memberCount = 0;
};

struct ChannelInfo {
    QString id;
    QString serverId;
    QString name;
    QString topic;
    int type = 0;  // 0=text, 1=voice, 2=announcement
    int position = 0;
    QStringList permissionOverwrites;
    QDateTime createdAt;
    bool isJoined = false;
    int unreadCount = 0;
    QString lastMessageId;
};

struct ReactionInfo {
    QString emoji;
    int count = 0;
    bool me = false;
    QStringList userIds;
};

struct MessageInfo {
    QString id;
    QString channelId;
    QString dmId;
    QString authorId;
    QString authorName;
    QString authorAvatar;
    QString content;
    QDateTime createdAt;
    QDateTime updatedAt;
    QString editedAt;
    QString replyToId;
    QString replyToAuthor;
    QString replyToContent;
    QStringList mentions;
    QList<ReactionInfo> reactions;
    bool isPinned = false;
    bool isOwn = false;
    QStringList attachments;
    QJsonArray attachmentData;  // full attachment objects (filename/url/content_type)
    QStringList embeds;
};

struct UserInfo {
    QString id;
    QString username;
    QString email;
    QString avatarUrl;
    QString status;  // online, idle, dnd, offline, invisible
    QString customStatus;
    QDateTime lastSeen;
    bool isBot = false;
    bool isBlocked = false;
    bool isFriend = false;
    QStringList mutualServers;
};

struct DMInfo {
    QString id;
    QStringList participantIds;
    QList<UserInfo> participants;
    QString lastMessageId;
    QDateTime lastMessageAt;
    int unreadCount = 0;
};

struct ErrorInfo {
    QString code;
    QString message;
    QJsonObject details;
};

} // namespace Protocol

// Register enums for Qt meta-system
Q_DECLARE_METATYPE(Protocol::MessageType)

#endif // MESSAGEPROTOCOL_H