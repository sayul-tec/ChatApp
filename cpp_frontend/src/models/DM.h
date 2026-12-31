#ifndef DM_H
#define DM_H

#include <QString>
#include <QDateTime>
#include <QJsonObject>
#include <QJsonArray>
#include "User.h"

struct DM {
    QString id;
    QStringList participantIds;
    QVector<User> participants;
    QString lastMessageId;
    QDateTime lastMessageAt;
    int unreadCount = 0;
    int mentionCount = 0;
    bool isGroup = false;
    QString name;
    QString iconUrl;
    QDateTime createdAt;
    
    static DM fromJson(const QJsonObject& obj) {
        DM d;
        d.id = obj["id"].toString();
        d.lastMessageId = obj["last_message_id"].toString();
        d.lastMessageAt = QDateTime::fromString(obj["last_message_at"].toString(), Qt::ISODateWithMs);
        d.unreadCount = obj["unread_count"].toInt();
        d.mentionCount = obj["mention_count"].toInt();
        d.isGroup = obj["is_group"].toBool();
        d.name = obj["name"].toString();
        d.iconUrl = obj["icon_url"].toString();
        d.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        
        QJsonArray participants = obj["participants"].toArray();
        for (const QJsonValue& p : participants) {
            QJsonObject po = p.toObject();
            d.participantIds.append(po["id"].toString());
            d.participants.append(User::fromJson(po));
        }
        return d;
    }
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["id"] = id;
        obj["last_message_id"] = lastMessageId;
        obj["last_message_at"] = lastMessageAt.toString(Qt::ISODateWithMs);
        obj["unread_count"] = unreadCount;
        obj["mention_count"] = mentionCount;
        obj["is_group"] = isGroup;
        obj["name"] = name;
        obj["icon_url"] = iconUrl;
        obj["created_at"] = createdAt.toString(Qt::ISODateWithMs);
        
        QJsonArray participantsArr;
        for (const User& u : participants) participantsArr.append(u.toJson());
        obj["participants"] = participantsArr;
        return obj;
    }
    
    QString displayName(const QString& currentUserId) const {
        if (isGroup && !name.isEmpty()) return name;
        
        for (const User& u : participants) {
            if (u.id != currentUserId) {
                return u.username;
            }
        }
        return "Unknown";
    }
    
    QString displayIcon(const QString& currentUserId) const {
        if (isGroup && !iconUrl.isEmpty()) return iconUrl;
        
        for (const User& u : participants) {
            if (u.id != currentUserId) {
                return u.avatarUrl;
            }
        }
        return "";
    }
};

#endif // DM_H