import java.io.FileInputStream
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("kotlin-parcelize")
    id("com.google.devtools.ksp")
}

// 读取本地 local.properties（已被 .gitignore 忽略，不入库）。
// Release 签名材料只从本地文件 / CI secrets 注入，仓库内不保存任何密钥。
val releaseProps = Properties().apply {
    val localProps = rootProject.file("local.properties")
    if (localProps.exists()) {
        FileInputStream(localProps).use { load(it) }
    }
}
val hasReleaseSigning = !releaseProps.getProperty("RELEASE_STORE_FILE").isNullOrBlank()

android {
    namespace = "com.freeproxy.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.freeproxy.app"
        minSdk = 24
        targetSdk = 33
        versionCode = 79
        versionName = "3.12.10"
        vectorDrawables { useSupportLibrary = true }

        // sing-box 原生库只保留 arm64（现代安卓手机），APK 体积大幅下降
        ndk { abiFilters += listOf("arm64-v8a") }
    }

    testOptions {
        unitTests {
            // 使用 testImplementation 引入的真实 org.json，而不是 Android 的空壳实现
            isReturnDefaultValues = false
        }
    }

    signingConfigs {
        // 固定调试签名：仓库内自带一份 debug keystore。
        // 不固定时，Gradle 会在每台构建机（含 CI runner）现场生成随机
        // debug.keystore，同一版本号两次构建的证书不同 —— 手机端就必须
        // 「卸载再装」，升级等于丢数据。密钥就是公开的 debug 凭据，
        // 只用于自签名分发，不代表任何身份。
        getByName("debug") {
            storeFile = rootProject.file("keystore/relay-debug.jks")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
        create("release") {
            if (hasReleaseSigning) {
                storeFile = file(releaseProps.getProperty("RELEASE_STORE_FILE"))
                storePassword = releaseProps.getProperty("RELEASE_STORE_PASSWORD")
                keyAlias = releaseProps.getProperty("RELEASE_KEY_ALIAS")
                keyPassword = releaseProps.getProperty("RELEASE_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            // 配置了本地 release keystore 时使用正式签名；否则回退 debug 签名（仅用于本地临时构建）。
            signingConfig = if (hasReleaseSigning) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions { jvmTarget = "17" }

    buildFeatures {
        compose = true
        viewBinding = true
        buildConfig = true
    }

    composeOptions { kotlinCompilerExtensionVersion = "1.5.8" }

    packaging {
        resources { excludes += "/META-INF/{AL2.0,LGPL2.1}" }
        // 压缩打包 .so（默认不压缩存储约 32MB → 压缩后约 15MB）
        jniLibs { useLegacyPackaging = true }
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.02.00")
    implementation(composeBom)

    implementation("androidx.core:core-ktx:1.12.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.7.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.7.0")
    implementation("androidx.activity:activity-compose:1.8.2")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.navigation:navigation-compose:2.7.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.7.0")

    // Room 数据库
    implementation("androidx.room:room-runtime:2.6.1")
    implementation("androidx.room:room-ktx:2.6.1")
    ksp("androidx.room:room-compiler:2.6.1")

    // OkHttp 网络
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.okhttp3:logging-interceptor:4.12.0")

    // JSON 解析
    implementation("com.google.code.gson:gson:2.10.1")

    // Kotlin Coroutines
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.7.3")

    // DataStore
    implementation("androidx.datastore:datastore-preferences:1.0.0")

    // Coil 图片加载
    implementation("io.coil-kt:coil-compose:2.5.0")

    // DocumentFile (导入导出用)
    implementation("androidx.documentfile:documentfile:1.0.1")

    // sing-box 真实内核（libbox AAR，加密节点 SS/VMess/VLESS/Trojan 出站）。
    // AAR 体积大且为构建产物，不入库；由 scripts/build-libbox.sh 从 sing-box v1.14.3 源码
    // 通过 gomobile 构建后放置到 app/libs/libbox.aar。
    implementation(files("libs/libbox.aar"))

    // CameraX + ML Kit：内置扫码添加节点
    implementation("androidx.camera:camera-core:1.3.1")
    implementation("androidx.camera:camera-camera2:1.3.1")
    implementation("androidx.camera:camera-lifecycle:1.3.1")
    implementation("androidx.camera:camera-view:1.3.1")
    implementation("com.google.mlkit:barcode-scanning:17.2.0")

    testImplementation("junit:junit:4.13.2")
    // Android 的 org.json 在 JVM 单元测试里是空壳（所有方法抛 "not mocked"），
    // 解析器大量使用 JSONObject，必须提供真实实现才能测。
    testImplementation("org.json:json:20231013")
    androidTestImplementation("androidx.test.ext:junit:1.1.5")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.5.1")
    debugImplementation("androidx.compose.ui:ui-tooling")
}
