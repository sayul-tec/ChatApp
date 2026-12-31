#ifndef CHANNEL_H
#define CHANNEL_H

#include <QString>
#include <QDateTime>
#include <QJsonObject>
#include <QJsonArray>

enum class ChannelType {
    Text = 0,
    Voice = 1,
    Category = 2,
    Announcement = 3,
    Thread = 4,
    DM = 5,
    GroupDM = 6
};

struct Channel {
    QString id;
    QString serverId;
    QString name;
    QString topic;
    ChannelType type = ChannelType::Text;
    int position = 0;
    QString parentId;  // For threads
    QStringList permissionOverwrites;
    QDateTime createdAt;
    bool isJoined = false;
    int unreadCount = 0;
    int mentionCount = 0;
    QString lastMessageId;
    QDateTime lastMessageAt;
    bool isPinned = false;
    bool nsfw = false;
    int bitrate = 64000;  // For voice
    int userLimit = 0;    // For voice
    int slowmode = 0;     // Slowmode in seconds
    
    static Channel fromJson(const QJsonObject& obj) {
        Channel c;
        c.id = obj["id"].toString();
        c.serverId = obj["server_id"].toString();
        c.name = obj["name"].toString();
        c.topic = obj["topic"].toString();
        c.type = static_cast<ChannelType>(obj["type"].toInt());
        c.position = obj["position"].toInt();
        c.parentId = obj["parent_id"].toString();
        c.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        c.isJoined = obj["is_joined"].toBool();
        c.unreadCount = obj["unread_count"].toInt();
        c.mentionCount = obj["mention_count"].toInt();
        c.lastMessageId = obj["last_message_id"].toString();
        c.lastMessageAt = QDateTime::fromString(obj["last_message_at"].toString(), Qt::ISODateWithMs);
        c.isPinned = obj["is_pinned"].toBool();
        c.nsfw = obj["nsfw"].toBool();
        c.bitrate = obj["bitrate"].toInt(64000);
        c.userLimit = obj["user_limit"].toInt();
        c.slowmode = obj["slowmode"].toInt();
        
        QJsonArray perms = obj["permission_overwrites"].toArray();
        for (const QJsonValue& p : perms) c.permissionOverwrites.append(p.toString());
        return c;
    }
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["id"] = id;
        obj["server_id"] = serverId;
        obj["name"] = name;
        obj["topic"] = topic;
        obj["type"] = static_cast<int>(type);
        obj["position"] = position;
        obj["parent_id"] = parentId;
        obj["created_at"] = createdAt.toString(Qt::ISODateWithMs);
        obj["is_joined"] = isJoined;
        obj["unread_count"] = unreadCount;
        obj["mention_count"] = mentionCount;
        obj["last_message_id"] = lastMessageId;
        obj["last_message_at"] = lastMessageAt.toString(Qt::ISODateWithMs);
        obj["is_pinned"] = isPinned;
        obj["nsfw"] = nsfw;
        obj["bitrate"] = bitrate;
        obj["user_limit"] = userLimit;
        obj["slowmode"] = slowmode;
        
        QJsonArray perms;
        for (const QString& p : permissionOverwrites) perms.append(p);
        obj["permission_overwrites"] = perms;
        return obj;
    }
    
    QString iconName() const {
        switch (type) {
            case ChannelType::Text: return "#";
            case ChannelType::Voice: return "🔊";
            case ChannelType::Category: return "📁";
            case ChannelType::Announcement: return "📢";
            case ChannelType::Thread: return "🧵";
            case ChannelType::DM: return "💬";
            case ChannelType::GroupDM: return "👥";
        }
        return "#";
    }
};

#endif // CHANNEL_H