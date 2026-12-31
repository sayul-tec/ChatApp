#ifndef SERVER_H
#define SERVER_H

#include <QString>
#include <QDateTime>
#include <QJsonObject>
#include <QJsonArray>
#include <QColor>

struct Server {
    QString id;
    QString name;
    QString description;
    QString iconUrl;
    QString ownerId;
    bool isMember = false;
    QStringList memberIds;
    int memberCount = 0;
    QDateTime createdAt;
    QStringList roles;
    QStringList features;
    int verificationLevel = 0;
    QString defaultChannelId;
    
    static Server fromJson(const QJsonObject& obj) {
        Server s;
        s.id = obj["id"].toString();
        s.name = obj["name"].toString();
        s.description = obj["description"].toString();
        s.iconUrl = obj["icon_url"].toString();
        s.ownerId = obj["owner_id"].toString();
        s.isMember = obj["is_member"].toBool();
        s.memberCount = obj["member_count"].toInt();
        s.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        s.verificationLevel = obj["verification_level"].toInt();
        s.defaultChannelId = obj["default_channel_id"].toString();
        
        QJsonArray members = obj["member_ids"].toArray();
        for (const QJsonValue& m : members) s.memberIds.append(m.toString());
        
        QJsonArray roles = obj["roles"].toArray();
        for (const QJsonValue& r : roles) s.roles.append(r.toString());
        
        QJsonArray features = obj["features"].toArray();
        for (const QJsonValue& f : features) s.features.append(f.toString());
        return s;
    }
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["id"] = id;
        obj["name"] = name;
        obj["description"] = description;
        obj["icon_url"] = iconUrl;
        obj["owner_id"] = ownerId;
        obj["is_member"] = isMember;
        obj["member_count"] = memberCount;
        obj["created_at"] = createdAt.toString(Qt::ISODateWithMs);
        obj["verification_level"] = verificationLevel;
        obj["default_channel_id"] = defaultChannelId;
        
        QJsonArray members;
        for (const QString& m : memberIds) members.append(m);
        obj["member_ids"] = members;
        
        QJsonArray rolesArr;
        for (const QString& r : roles) rolesArr.append(r);
        obj["roles"] = rolesArr;
        
        QJsonArray featuresArr;
        for (const QString& f : features) featuresArr.append(f);
        obj["features"] = featuresArr;
        return obj;
    }
};

#endif // SERVER_H