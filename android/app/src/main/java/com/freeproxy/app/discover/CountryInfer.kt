package com.freeproxy.app.discover

/**
 * 从节点名称推断国家/地区。
 *
 * 订阅节点名通常带旗帜 emoji（🇭🇰 香港A[BGP]）或中文/英文地名（香港01、JP Tokyo），
 * 但上游数据没有结构化国家字段，导致界面显示「地区未知」。这里统一做名称推断，
 * 抓取器与订阅解析共用，保证三端口径一致。
 */
object CountryInfer {

    data class Region(val country: String, val code: String)

    /** 旗帜 emoji（Regional Indicator 对）→ 地区 */
    private val FLAG_MAP: Map<String, Region> = mapOf(
        "🇭🇰" to Region("中国香港", "HK"), "🇲🇴" to Region("中国澳门", "MO"),
        "🇹🇼" to Region("中国台湾", "TW"), "🇨🇳" to Region("中国", "CN"),
        "🇺🇸" to Region("美国", "US"), "🇯🇵" to Region("日本", "JP"),
        "🇰🇷" to Region("韩国", "KR"), "🇸🇬" to Region("新加坡", "SG"),
        "🇩🇪" to Region("德国", "DE"), "🇬🇧" to Region("英国", "GB"),
        "🇫🇷" to Region("法国", "FR"), "🇨🇦" to Region("加拿大", "CA"),
        "🇦🇺" to Region("澳大利亚", "AU"), "🇷🇺" to Region("俄罗斯", "RU"),
        "🇳🇱" to Region("荷兰", "NL"), "🇹🇷" to Region("土耳其", "TR"),
        "🇲🇾" to Region("马来西亚", "MY"), "🇵🇭" to Region("菲律宾", "PH"),
        "🇮🇩" to Region("印度尼西亚", "ID"), "🇹🇭" to Region("泰国", "TH"),
        "🇮🇳" to Region("印度", "IN"), "🇻🇳" to Region("越南", "VN"),
        "🇧🇷" to Region("巴西", "BR"), "🇦🇷" to Region("阿根廷", "AR"),
        "🇲🇽" to Region("墨西哥", "MX"), "🇨🇭" to Region("瑞士", "CH"),
        "🇸🇪" to Region("瑞典", "SE"), "🇳🇴" to Region("挪威", "NO"),
        "🇫🇮" to Region("芬兰", "FI"), "🇮🇹" to Region("意大利", "IT"),
        "🇪🇸" to Region("西班牙", "ES"), "🇵🇱" to Region("波兰", "PL"),
        "🇺🇦" to Region("乌克兰", "UA"), "🇿🇦" to Region("南非", "ZA"),
        "🇦🇪" to Region("阿联酋", "AE"), "🇸🇦" to Region("沙特", "SA"),
        "🇮🇱" to Region("以色列", "IL"), "🇪🇬" to Region("埃及", "EG"),
    )

    /** 中文/英文地名 → 地区（长词优先，避免「香港」误匹配「香港BGP」等） */
    private val NAME_MAP: List<Pair<Regex, Region>> = listOf(
        Regex("(香港|HK|Hong ?Kong)", RegexOption.IGNORE_CASE) to Region("中国香港", "HK"),
        Regex("(澳门|Macao|Macau)", RegexOption.IGNORE_CASE) to Region("中国澳门", "MO"),
        Regex("(台湾|台灣|Taiwan)", RegexOption.IGNORE_CASE) to Region("中国台湾", "TW"),
        Regex("(日本|东京|大阪|JP|Japan|Tokyo|Osaka)", RegexOption.IGNORE_CASE) to Region("日本", "JP"),
        Regex("(韩国|韓國|KR|Korea|Seoul)", RegexOption.IGNORE_CASE) to Region("韩国", "KR"),
        Regex("(新加坡|SG|Singapore)", RegexOption.IGNORE_CASE) to Region("新加坡", "SG"),
        Regex("(美国|美國|US|USA|America|Los ?Angeles|New ?York|Seattle|San ?Jose)", RegexOption.IGNORE_CASE) to Region("美国", "US"),
        Regex("(德国|德國|DE|Germany|Frankfurt)", RegexOption.IGNORE_CASE) to Region("德国", "DE"),
        Regex("(英国|英國|GB|UK|Britain|London)", RegexOption.IGNORE_CASE) to Region("英国", "GB"),
        Regex("(法国|法國|FR|France|Paris)", RegexOption.IGNORE_CASE) to Region("法国", "FR"),
        Regex("(加拿大|CA|Canada|Toronto|Vancouver)", RegexOption.IGNORE_CASE) to Region("加拿大", "CA"),
        Regex("(澳大利亚|澳洲|AU|Australia|Sydney)", RegexOption.IGNORE_CASE) to Region("澳大利亚", "AU"),
        Regex("(俄罗斯|俄羅斯|RU|Russia|Moscow)", RegexOption.IGNORE_CASE) to Region("俄罗斯", "RU"),
        Regex("(荷兰|荷蘭|NL|Netherlands|Amsterdam)", RegexOption.IGNORE_CASE) to Region("荷兰", "NL"),
        Regex("(土耳其|TR|Turkey|Istanbul)", RegexOption.IGNORE_CASE) to Region("土耳其", "TR"),
        Regex("(马来西亚|大馬|MY|Malaysia)", RegexOption.IGNORE_CASE) to Region("马来西亚", "MY"),
        Regex("(菲律宾|菲律賓|PH|Philippines|Manila)", RegexOption.IGNORE_CASE) to Region("菲律宾", "PH"),
        Regex("(印度尼西亚|印尼|ID|Indonesia|Jakarta)", RegexOption.IGNORE_CASE) to Region("印度尼西亚", "ID"),
        Regex("(泰国|泰國|TH|Thailand|Bangkok)", RegexOption.IGNORE_CASE) to Region("泰国", "TH"),
        Regex("(印度|IN|India|Mumbai)", RegexOption.IGNORE_CASE) to Region("印度", "IN"),
        Regex("(越南|VN|Vietnam)", RegexOption.IGNORE_CASE) to Region("越南", "VN"),
        Regex("(巴西|BR|Brazil)", RegexOption.IGNORE_CASE) to Region("巴西", "BR"),
        Regex("(瑞士|CH|Switzerland|Zurich)", RegexOption.IGNORE_CASE) to Region("瑞士", "CH"),
        Regex("(瑞典|SE|Sweden)", RegexOption.IGNORE_CASE) to Region("瑞典", "SE"),
        Regex("(挪威|NO|Norway)", RegexOption.IGNORE_CASE) to Region("挪威", "NO"),
        Regex("(芬兰|FI|Finland)", RegexOption.IGNORE_CASE) to Region("芬兰", "FI"),
        Regex("(意大利|IT|Italy|Milan)", RegexOption.IGNORE_CASE) to Region("意大利", "IT"),
        Regex("(西班牙|ES|Spain|Madrid)", RegexOption.IGNORE_CASE) to Region("西班牙", "ES"),
        Regex("(波兰|PL|Poland)", RegexOption.IGNORE_CASE) to Region("波兰", "PL"),
        Regex("(阿联酋|迪拜|AE|Dubai|Emirates)", RegexOption.IGNORE_CASE) to Region("阿联酋", "AE"),
    )

    /**
     * 从节点名推断地区；推断不出返回 null（UI 显示「地区未知」）。
     */
    fun infer(nodeName: String): Region? {
        if (nodeName.isBlank()) return null
        // 1) 旗帜 emoji 精确匹配
        for ((flag, region) in FLAG_MAP) {
            if (nodeName.contains(flag)) return region
        }
        // 2) 文本地名匹配
        for ((re, region) in NAME_MAP) {
            if (re.containsMatchIn(nodeName)) return region
        }
        return null
    }
}
