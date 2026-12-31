#ifndef MESSAGE_H
#define MESSAGE_H

#include <QString>
#include <QDateTime>
#include <QJsonObject>
#include <QJsonArray>
#include <QVector>
#include "Channel.h"
#include "User.h"

struct Reaction {
    QString emoji;
    int count = 0;
    bool me = false;
    QStringList userIds;
    
    static Reaction fromJson(const QJsonObject& obj) {
        Reaction r;
        r.emoji = obj["emoji"].toString();
        r.count = obj["count"].toInt();
        r.me = obj["me"].toBool();
        
        QJsonArray users = obj["user_ids"].toArray();
        for (const QJsonValue& u : users) r.userIds.append(u.toString());
        return r;
    }
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["emoji"] = emoji;
        obj["count"] = count;
        obj["me"] = me;
        QJsonArray users;
        for (const QString& u : userIds) users.append(u);
        obj["user_ids"] = users;
        return obj;
    }
};

struct Attachment {
    QString id;
    QString filename;
    QString url;
    QString proxyUrl;
    int size = 0;
    int width = 0;
    int height = 0;
    QString contentType;
    
    static Attachment fromJson(const QJsonObject& obj) {
        Attachment a;
        a.id = obj["id"].toString();
        a.filename = obj["filename"].toString();
        a.url = obj["url"].toString();
        a.proxyUrl = obj["proxy_url"].toString();
        a.size = obj["size"].toInt();
        a.width = obj["width"].toInt();
        a.height = obj["height"].toInt();
        a.contentType = obj["content_type"].toString();
        return a;
    }
};

struct Embed {
    QString title;
    QString description;
    QString url;
    QDateTime timestamp;
    QColor color;
    QString footerText;
    QString footerIcon;
    QString imageUrl;
    QString thumbnailUrl;
    QString authorName;
    QString authorUrl;
    QString authorIcon;
    QVector<QPair<QString, QString>> fields;
    
    static Embed fromJson(const QJsonObject& obj) {
        Embed e;
        e.title = obj["title"].toString();
        e.description = obj["description"].toString();
        e.url = obj["url"].toString();
        e.timestamp = QDateTime::fromString(obj["timestamp"].toString(), Qt::ISODateWithMs);
        e.color = QColor(obj["color"].toString("#00ffff"));
        e.footerText = obj["footer_text"].toString();
        e.footerIcon = obj["footer_icon"].toString();
        e.imageUrl = obj["image_url"].toString();
        e.thumbnailUrl = obj["thumbnail_url"].toString();
        e.authorName = obj["author_name"].toString();
        e.authorUrl = obj["author_url"].toString();
        e.authorIcon = obj["author_icon"].toString();
        
        QJsonArray fields = obj["fields"].toArray();
        for (const QJsonValue& f : fields) {
            QJsonObject field = f.toObject();
            e.fields.append({field["name"].toString(), field["value"].toString()});
        }
        return e;
    }
};

struct Message {
    QString id;
    QString channelId;
    QString dmId;
    QString authorId;
    User author;
    QString content;
    QDateTime createdAt;
    QDateTime updatedAt;
    QString editedAt;
    QString replyToId;
    QString replyToAuthor;
    QString replyToContent;
    QStringList mentions;
    QVector<Reaction> reactions;
    QVector<Attachment> attachments;
    QVector<Embed> embeds;
    bool isPinned = false;
    bool isOwn = false;
    bool isTTS = false;
    int flags = 0;
    QString type = "default";  // default, reply, system, thread_starter
    QString applicationId;
    
    // For UI
    bool showAuthor = true;
    bool isNewDay = false;
    bool isContinuation = false;
    bool mentionedMe = false;  // client-side: @mention of the signed-in user
    bool dmSeen = false;       // DM only: the other side has read this message
    int replyDepth = 0;
    
    static Message fromJson(const QJsonObject& obj) {
        Message m;
        m.id = obj["id"].toString();
        m.channelId = obj["channel_id"].toString();
        m.dmId = obj["dm_id"].toString();
        m.authorId = obj["author_id"].toString();
        m.author = User::fromJson(obj["author"].toObject());
        m.content = obj["content"].toString();
        m.createdAt = QDateTime::fromString(obj["created_at"].toString(), Qt::ISODateWithMs);
        
        if (obj.contains("updated_at") && !obj["updated_at"].isNull()) {
            m.updatedAt = QDateTime::fromString(obj["updated_at"].toString(), Qt::ISODateWithMs);
        }
        if (obj.contains("edited_at") && !obj["edited_at"].isNull()) {
            m.editedAt = obj["edited_at"].toString();
        }
        
        m.replyToId = obj["reply_to_id"].toString();
        m.replyToAuthor = obj["reply_to_author"].toString();
        m.replyToContent = obj["reply_to_content"].toString();
        
        QJsonArray mentions = obj["mentions"].toArray();
        for (const QJsonValue& v : mentions) m.mentions.append(v.toString());
        
        QJsonArray reactions = obj["reactions"].toArray();
        for (const QJsonValue& r : reactions) {
            m.reactions.append(Reaction::fromJson(r.toObject()));
        }
        
        QJsonArray attachments = obj["attachments"].toArray();
        for (const QJsonValue& a : attachments) {
            m.attachments.append(Attachment::fromJson(a.toObject()));
        }
        
        QJsonArray embeds = obj["embeds"].toArray();
        for (const QJsonValue& e : embeds) {
            m.embeds.append(Embed::fromJson(e.toObject()));
        }
        
        m.isPinned = obj["is_pinned"].toBool();
        m.isOwn = obj["is_own"].toBool();
        m.isTTS = obj["tts"].toBool();
        m.flags = obj["flags"].toInt();
        m.type = obj["type"].toString("default");
        m.applicationId = obj["application_id"].toString();
        
        return m;
    }
    
    QJsonObject toJson() const {
        QJsonObject obj;
        obj["id"] = id;
        obj["channel_id"] = channelId;
        obj["dm_id"] = dmId;
        obj["author_id"] = authorId;
        obj["author"] = author.toJson();
        obj["content"] = content;
        obj["created_at"] = createdAt.toString(Qt::ISODateWithMs);
        obj["updated_at"] = updatedAt.toString(Qt::ISODateWithMs);
        obj["edited_at"] = editedAt;
        obj["reply_to_id"] = replyToId;
        obj["reply_to_author"] = replyToAuthor;
        obj["reply_to_content"] = replyToContent;
        
        QJsonArray mentions;
        for (const QString& m : this->mentions) mentions.append(m);
        obj["mentions"] = mentions;

        QJsonArray reactions;
        for (const Reaction& r : this->reactions) reactions.append(r.toJson());
        obj["reactions"] = reactions;

        QJsonArray attachments;
        for (const Attachment& a : this->attachments) {
            QJsonObject aObj;
            aObj["id"] = a.id;
            aObj["filename"] = a.filename;
            aObj["url"] = a.url;
            aObj["size"] = a.size;
            attachments.append(aObj);
        }
        obj["attachments"] = attachments;
        
        obj["is_pinned"] = isPinned;
        obj["is_own"] = isOwn;
        obj["tts"] = isTTS;
        obj["flags"] = flags;
        obj["type"] = type;
        obj["application_id"] = applicationId;
        return obj;
    }
    
    bool hasContent() const {
        return !content.trimmed().isEmpty() || !attachments.isEmpty() || !embeds.isEmpty();
    }
    
    bool isSystemMessage() const {
        return type != "default" && type != "reply";
    }
};

#endif // MESSAGE_H