// SPDX-License-Identifier: LGPL-2.1-or-later

#include <QCoreApplication>
#include <QRegularExpression>
#include <QStringList>
#include <QVector>

#include "NumberText.h"
#include "Language/Translator.h"


using namespace Gui;

namespace
{

struct Bracket
{
    bool function;   // the arguments of a function
    bool semicolon;  // its arguments are separated by semicolons
};

/// Thousands: 1 to 3 digits and no leading zero, then groups of 3, or of 2 (Indian) with 3 in the last one
bool properGroups(const QStringList& groups)
{
    const auto first = groups.front().size();
    if (groups.size() < 2 || first < 1 || first > 3 || groups.front().startsWith(QLatin1Char('0'))
        || groups.back().size() != 3) {
        return false;
    }
    for (int i = 1; i < groups.size() - 1; ++i) {
        const auto size = groups[i].size();
        if ((size != 3 && size != 2) || size != groups[1].size() || (size == 2 && first == 3)) {
            return false;
        }
    }
    return true;
}

QString interfaceDecimalSign()
{
    auto translator = Translator::instance();
    return QLocale(QString::fromStdString(translator->locale(translator->activeLanguage()))).decimalPoint();
}

/// One number: digits with signs between them, or one sign in front
bool readNumber(const QString& text, const QLocale& format, const QString& decimal, QString& plain, QString* why)
{
    const auto isPoint = [](QChar c) {
        return c == QLatin1Char('.') || c == QLatin1Char(',');
    };
    QStringList groups {QString()};
    QString signs;
    for (QChar c : text) {
        if (c.isDigit()) {
            groups.back() += c;
        }
        else {
            signs += isPoint(c) ? QString(c) : format.groupSeparator();  // see groupPattern
            groups << QString();
        }
    }

    if (signs.isEmpty()) {
        plain = text;
        return true;
    }

    const QChar last = signs.back();
    const QString whole = groups.mid(0, groups.size() - 1).join(QString());
    bool isDecimal = false;
    bool isThousands = false;
    if (signs.count(last) < signs.size()) {  // rule 2
        const QString before = signs.chopped(1);
        isDecimal = isPoint(last) && before.count(before.front()) == before.size() && before.front() != last
            && properGroups(groups.mid(0, groups.size() - 1));
    }
    else if (!properGroups(groups)) {  // rule 1
        isDecimal = signs.size() == 1 && isPoint(last);
    }
    else if (signs.size() > 1) {  // rule 4
        isThousands = true;
    }
    else if (QString(last) != format.groupSeparator()) {  // rule 3
        isDecimal = true;
    }
    else if (QString(last) != interfaceDecimalSign()) {
        isThousands = true;
    }
    else {
        if (why) {
            *why = QCoreApplication::translate("Gui::NumberText", "'%1' is unclear: type %2 or %3.")
                       .arg(text, whole + groups.back(), whole + format.decimalPoint() + groups.back());
        }
        return false;
    }

    if (!isDecimal && !isThousands) {
        if (why) {
            *why = QCoreApplication::translate("Gui::NumberText", "'%1' is not a number.").arg(text);
        }
        return false;
    }
    plain = isDecimal ? whole + decimal + groups.back() : whole + groups.back();
    return true;
}

/// A format groups with a narrow space or with one of the two apostrophes, and people type the one on their keyboard:
/// "1 234", but not the "1 1/2" of a fraction
QString groupPattern(const QString& groupSign)
{
    if (!groupSign.isEmpty() && groupSign.front().isSpace()) {
        return QStringLiteral(R"([ \x{a0}\x{202f}](?=[0-9]+(?![0-9/])))");
    }
    if (groupSign == QLatin1String("'") || groupSign == QChar(0x2019)) {
        return QStringLiteral(R"(['\x{2019}])");
    }
    return QRegularExpression::escape(groupSign);
}

/// Names, cell addresses and texts in << >>, which are not read; numbers; brackets and argument signs; the rest
QRegularExpression tokens(const QString& groupSign)
{
    return QRegularExpression(
        QStringLiteral(
            R"((?<skip><<(?:\\.|[^\\>]|>(?!>))*>>|[\p{L}_$][\p{L}\p{N}_$]*(?:\.[\p{L}_$][\p{L}\p{N}_$]*)*))"
            R"(|(?<number>[.,]?[0-9]+(?:(?:[.,]|%1)[0-9]+)*)|(?<other>\s+|.))"
        )
            .arg(groupPattern(groupSign)),
        QRegularExpression::DotMatchesEverythingOption
    );
}

}  // namespace

bool NumberText::toPlain(
    const QString& text,
    const QLocale& format,
    QString& plain,
    QString* why,
    const QString& decimal
)
{
    // A semicolon in the brackets of a function says that no comma there separates arguments
    const auto separatorsIn = [&text](qsizetype from) {
        int depth = 0;
        for (auto i = from; i < text.size() && depth >= 0; ++i) {
            const QChar c = text[i];
            if (c == QLatin1Char(';') && depth == 0) {
                return true;
            }
            depth += c == QLatin1Char('(') ? 1 : (c == QLatin1Char(')') ? -1 : 0);
        }
        return false;
    };

    const bool commaSeparates = format.decimalPoint() != QLatin1String(",");
    const QString comma = QStringLiteral(",");
    QString result;
    QVector<Bracket> brackets;
    bool afterName = false;     // a bracket now would hold the arguments of a function
    bool afterOperand = false;  // a sign now cannot begin a number
    auto it = tokens(format.groupSeparator()).globalMatch(text);
    while (it.hasNext()) {
        const auto match = it.next();
        const QString token = match.captured(0);
        if (!match.captured(QStringLiteral("skip")).isEmpty()) {
            result += token;
            afterName = afterOperand = true;
            continue;
        }
        if (!match.captured(QStringLiteral("number")).isEmpty()) {
            QStringList parts(token);
            const bool arguments = !brackets.isEmpty() && brackets.back().function;
            if (arguments && !brackets.back().semicolon && commaSeparates) {
                parts = token.split(comma);
            }
            else if (afterOperand && token.startsWith(comma)) {
                parts = QStringList({QString(), token.mid(1)});
            }
            for (int i = 0; i < parts.size(); ++i) {
                QString number;
                if (!readNumber(parts[i], format, decimal, number, why)) {
                    return false;
                }
                result += (i > 0 ? (arguments ? QStringLiteral(";") : comma) : QString()) + number;
            }
            afterName = false;
            afterOperand = true;
            continue;
        }
        result += token;
        if (token == QLatin1String("(")) {
            brackets.append({afterName, separatorsIn(match.capturedEnd())});
            afterName = afterOperand = false;
        }
        else if (token == QLatin1String(")")) {
            if (!brackets.isEmpty()) {
                brackets.removeLast();
            }
            afterName = false;
            afterOperand = true;
        }
        else if (!token.front().isSpace()) {
            afterName = false;
            afterOperand = token == QLatin1String("]") || token == QLatin1String("\"") || token == QLatin1String("'");
        }
    }
    plain = result;
    return true;
}

QString NumberText::ownText(const QString& text, const QLocale& format)
{
    QString plain;
    if (toPlain(text, format, plain)) {
        return text;
    }
    static const QString between = QStringLiteral("(?<=[0-9])%1(?=[0-9])");
    return QString(text).remove(QRegularExpression(between.arg(QRegularExpression::escape(format.groupSeparator()))));
}

QString NumberText::formulaText(const QString& text, const QLocale& format)
{
    if (format.decimalPoint() == QLatin1String(".")) {
        return text;
    }
    QString result;
    auto it = tokens(QStringLiteral(".")).globalMatch(text);
    while (it.hasNext()) {
        const auto match = it.next();
        QString token = match.captured(0);
        if (!match.captured(QStringLiteral("number")).isEmpty()) {
            token.replace(QLatin1Char('.'), format.decimalPoint());
        }
        result += token;
    }
    return result;
}
