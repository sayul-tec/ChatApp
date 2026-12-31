#ifndef USER_H
#define USER_H

#include <QString>
#include <QDateTime>
#include <QJsonObject>
#include <QJsonArray>
#include <QColor>

struct User {
    QString id;
    QString username;
    QString email;
    QString avatarUrl;
    QString status = "offline";  // online, idle, dnd, invisible, offline
    QString customStatus;
    QDateTime lastSeen;
    bool isBot = false;
    bool isBlocked = false;
    bool isFriend = false;
    QStringList mutualServers;
    QDateTime createdAt;
    
    // Computed
    QColor statusColor() const {
        if (status == "online") return QColor("#43b581");
        if (status == "idle") return QColor("#faa61a");
        if (status == "dnd") return QColor("#f04747");
        return QColor("#747f8d");
    }
    
    QString displayName() const { return username; }
    QString initials() const {
        QStringList parts = username.split(' ', Qt::SkipEmptyParts);
        if (parts.size() >= 2 && !parts[0].isEmpty() && !parts[1].isEmpty()) {
            return QString(parts[0][0]).toUpper() + QString(parts[1][0]).toUpper();
        }
        return username.left(2).toUpper();
    }
    
    static User fromJson(const QJsonObject& obj) {
        User u;
        u.id = obj["id"].toString();
        u.username = obj["username"].toString();
        u.email = obj["email"].toString();
        u.avatarUrl = obj["avatar_url"].toString();
        u.status = obj["status"].toString("offline");
        u.customStatus = obj["custom_status"].toString();
        u.lastSeen = QDateTime::fromString(obj["last_seen"].toString(), Qt::ISODateWithMs);
        u.isBot = obj["is_bot"].toBool();
        u.isBlocked = obj["is_blocked"].toBool();
        u.isFriend = obj["is_friend"].toBool();
        u.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        
        QJsonArray mutual = obj["mutual_servers"].toArray();
        for (const QJsonValue& m : mutual) u.mutualServers.append(m.toString());
        return u;
    }
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["id"] = id;
        obj["username"] = username;
        obj["email"] = email;
        obj["avatar_url"] = avatarUrl;
        obj["status"] = status;
        obj["custom_status"] = customStatus;
        obj["last_seen"] = lastSeen.toString(Qt::ISODateWithMs);
        obj["is_bot"] = isBot;
        obj["is_blocked"] = isBlocked;
        obj["is_friend"] = isFriend;
        
        QJsonArray mutual;
        for (const QString& s : mutualServers) mutual.append(s);
        obj["mutual_servers"] = mutual;
        
        obj["created_at"] = createdAt.toString(Qt::ISODateWithMs);
        return obj;
    }
};

#endif // USER_H