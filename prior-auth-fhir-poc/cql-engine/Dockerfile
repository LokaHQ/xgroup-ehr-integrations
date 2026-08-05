# NOTE: cqf-fhir-cql/cqf-fhir-utility (and their transitive HAPI FHIR 8.x / cql-to-elm-jvm
# dependencies) ship class files requiring a JDK 17+ compiler and runtime, so this uses
# temurin-17 images rather than temurin-11 (the JDK originally assumed for this service).

FROM maven:3.9-eclipse-temurin-17 AS build

WORKDIR /build

COPY cql-engine/pom.xml ./pom.xml
COPY cql-engine/src ./src

RUN mvn -q package -DskipTests

FROM eclipse-temurin:17-jre

WORKDIR /app

COPY --from=build /build/target/cql-engine.jar ./cql-engine.jar

EXPOSE 8082
CMD ["java", "-jar", "cql-engine.jar"]
