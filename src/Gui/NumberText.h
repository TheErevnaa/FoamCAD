// SPDX-License-Identifier: LGPL-2.1-or-later

#ifndef GUI_NUMBERTEXT_H
#define GUI_NUMBERTEXT_H

#include <QLocale>
#include <QString>

namespace Gui
{

/**
 * Reads the numbers in a typed text: which sign is the decimal sign and which one separates thousands.
 * One rule for all number boxes (PLAN-038, F-14-1). The same rule for the App side is
 * foamcad/cad/number_text.py; Test/p38_number_cases.py is the one table that checks both.
 *
 * 1. A sign that forms no proper thousands group is the decimal sign: 0,5  12,75  1234,567  0,125.
 * 2. Both signs in one number: the last is the decimal sign, the ones before must be proper groups.
 * 3. One sign with exactly three digits behind it: the format's decimal sign and a sign the format does not
 *    use are decimal; the format's group sign separates thousands, unless it is the decimal sign of the
 *    interface language: then the text is unclear.
 * 4. The same sign twice or more separates thousands if all groups are proper.
 */
namespace NumberText
{
/**
 * Writes every number in \a text without groups and with \a decimal as decimal sign, everything else as it is.
 * In the brackets of a function a comma between arguments becomes a semicolon.
 * Returns false, with the reason in \a why, if a number is unclear or is none; \a plain is then unchanged.
 */
bool toPlain(
    const QString& text,
    const QLocale& format,
    QString& plain,
    QString* why = nullptr,
    const QString& decimal = QStringLiteral(".")
);

/// A text the program wrote in \a format, without the group signs if the rule could not read it back.
QString ownText(const QString& text, const QLocale& format);

/// The text of a stored formula (always with a point) in the signs of \a format, so that it is read back alike.
QString formulaText(const QString& text, const QLocale& format);
}  // namespace NumberText

}  // namespace Gui

#endif  // GUI_NUMBERTEXT_H
