#ifndef EMOJIPICKER_H
#define EMOJIPICKER_H

#include <QWidget>
#include <QMap>
#include <QStringList>

class QLineEdit;
class QTableWidget;
class QTabWidget;
class QVBoxLayout;
class QCompleter;

class EmojiPicker : public QWidget
{
    Q_OBJECT

public:
    explicit EmojiPicker(QWidget *parent = nullptr);
    ~EmojiPicker() override = default;

    void setTargetInput(QLineEdit* input);
    QStringList getFrequentlyUsed() const;
    void addToFrequentlyUsed(const QString& emoji);

signals:
    void emojiSelected(const QString& emoji);

private slots:
    void onEmojiClicked(int row, int column);
    void onTabChanged(int index);
    void onSearchTextChanged(const QString& text);

private:
    void setupUI();
    void populateEmojis();

    QLineEdit* m_targetInput = nullptr;
    QTabWidget* m_tabWidget = nullptr;
    QMap<QString, QTableWidget*> m_categoryTables;
    QMap<QString, QStringList> m_emojiCategories;
    QStringList m_frequentlyUsed;
    QCompleter* m_completer = nullptr;
    QLineEdit* m_searchEdit = nullptr;
};

#endif // EMOJIPICKER_H